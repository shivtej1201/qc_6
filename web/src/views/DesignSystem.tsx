import { useState, type ReactNode } from "react";
import {
  Breadcrumbs, Button, ConfirmDialog, DataTable, Drawer, EmptyState, ErrorBox, Field, FilterBar, HealthMeter, HttpStatus, IconButton,
  MenuButton, PageHeader, Pager, Panel, PartialNotice, RUN_STATUS, SEO_STATUS, SectionNav, SegmentedControl, SeoStatusBadge, Skeleton,
  Stat, StatusBadge, Tabs, useToast, type Column, type RunStatus, type SeoStatus, type SortState,
} from "../components/ui";
import { Icon } from "../ui";

/* The design system as a working page (#/design, Settings › Design system). The living reference for every shared
   component in components/ui: each one is shown working, with a line on when to use it. Every control here does what
   it says; tests/test_e2e_shell.py and test_e2e_routes.py run axe, overflow and keyboard checks on it.
   The sample rows are labelled as samples on the page: this screen shows components, not site data. */

const COLOURS: [string, string][] = [
  ["--ground", "Page"], ["--surface", "Panel"], ["--surface-2", "Raised"], ["--line", "Lines"], ["--ink", "Text"],
  ["--ink-2", "Secondary text"], ["--ink-3", "Quiet text"], ["--measure", "Primary (teal)"], ["--marker", "Accent (amber)"],
  ["--critical", "Critical"], ["--high", "High"], ["--medium", "Medium"], ["--low", "Low"], ["--good", "Good"],
];
const TYPE: [string, string][] = [["--fs-xs", "12 px · captions, table labels"], ["--fs-sm", "13 px · secondary text"], ["--fs-md", "14 px · body"],
  ["--fs-lg", "16 px · panel titles"], ["--fs-xl", "20 px · section headings"], ["--fs-2xl", "24 px · page titles"]];
const SPACE = ["--sp-1", "--sp-2", "--sp-3", "--sp-4", "--sp-5", "--sp-6", "--sp-7", "--sp-8"];

type Sample = { id: number; url: string; status: SeoStatus; http: number | null; pages: number | null };
const SAMPLE: Sample[] = Array.from({ length: 12 }, (_, i) => ({
  id: i + 1, url: `/sample/${String.fromCharCode(97 + i)}`,
  status: (["FAIL", "PASS", "NOT_TESTED", "WARNING"] as SeoStatus[])[i % 4],
  http: [200, 404, 301, null][i % 4], pages: i % 4 === 2 ? null : (i * 7) % 41,
}));
const PAGE = 5;

/** One entry in the reference: the component's name, when to use it, and the component itself. */
function Spec({ name, use, children }: { name: string; use: string; children: ReactNode }) {
  return (
    <div className="ds-spec">
      <p className="ds-name"><code>{name}</code><span>{use}</span></p>
      <div className="ds-demo">{children}</div>
    </div>
  );
}

export function DesignSystemView() {
  const toast = useToast();
  const [tab, setTab] = useState("status");
  const [drawer, setDrawer] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const [view, setView] = useState<"list" | "board">("list");
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<SortState | null>(null);
  const [offset, setOffset] = useState(0);
  const [picked, setPicked] = useState<number | null>(null);
  const cols: Column<Sample>[] = [
    { key: "url", header: "Address", bare: true, cell: (r) => <span className="mono">{r.url}</span>, sortValue: (r) => r.url },
    { key: "status", header: "Status", cell: (r) => <SeoStatusBadge status={r.status} />, sortValue: (r) => r.status },
    { key: "http", header: "HTTP", cell: (r) => <HttpStatus code={r.http} />, sortValue: (r) => r.http },
    { key: "pages", header: "Pages", numeric: true, cell: (r) => (r.pages === null ? "—" : r.pages), sortValue: (r) => r.pages },
  ];
  const shown = SAMPLE.filter((r) => (!filters.status || r.status === filters.status) && (!q.trim() || r.url.includes(q.trim())));
  return (
    <div className="view">
      <PageHeader title="Design system"
        lede="The tokens and components every CrawlPulse screen is built from, each shown working with a line on when to use it. Sample values only; no site data." />
      <div className="form-layout ds-layout">
        <SectionNav sections={[["ds-colour", "Colour"], ["ds-type", "Type and spacing"], ["ds-comp", "Components"]]} />
        <div className="ds-col">
          <Panel title="Colour tokens" labelledBy="ds-colour">
            <div className="ds-grid">
              {COLOURS.map(([v, l]) => (
                <div key={v} className="ds-swatch"><i data-token={v} aria-hidden="true" /><span>{l}<code>{v}</code></span></div>
              ))}
            </div>
            <p className="basis">Status colours always come with a word or an icon, never alone. Both themes use the same names.</p>
          </Panel>

          <Panel title="Type and spacing" labelledBy="ds-type">
            <ul className="ds-type" role="list">
              {TYPE.map(([v, l]) => <li key={v} data-token={v}><span>The quick brown fox</span><code>{v}</code><small>{l}</small></li>)}
            </ul>
            <div className="ds-space" aria-label="Spacing scale" role="img">
              {SPACE.map((v) => <span key={v} data-token={v}><i /><code>{v}</code></span>)}
            </div>
            <p className="basis">Display font for page titles, body font for everything else, mono for addresses, code and figures in tables.</p>
          </Panel>

          <Panel title="Components" labelledBy="ds-comp" className="ds-panel">
            <Tabs label="Component groups" value={tab} onChange={setTab} tabs={[
              { id: "status", label: "Status" }, { id: "actions", label: "Actions" }, { id: "navigation", label: "Navigation" },
              { id: "data", label: "Data" }, { id: "states", label: "States" }, { id: "layout", label: "Layout" }]}>
              {tab === "status" && (
                <div className="ds-stack">
                  <Spec name="SeoStatusBadge" use="The result of an SEO rule. Not tested is its own state, never a pass.">
                    <div className="ds-row">{(Object.keys(SEO_STATUS) as SeoStatus[]).map((s) => <SeoStatusBadge key={s} status={s} />)}</div>
                  </Spec>
                  <Spec name="RunStatusBadge / StatusBadge" use="The state of a check, a journey or a service. Tone plus a word.">
                    <div className="ds-row">{(Object.keys(RUN_STATUS) as RunStatus[]).map((s) => <StatusBadge key={s} tone={RUN_STATUS[s].tone} label={RUN_STATUS[s].label} />)}</div>
                  </Spec>
                  <Spec name="HttpStatus" use="An HTTP answer: 2xx pass, 3xx warn, 4xx and 5xx fail, none is No answer.">
                    <div className="ds-row">{[200, 301, 404, 503, null].map((c) => <HttpStatus key={String(c)} code={c} />)}</div>
                  </Spec>
                  <Spec name="HealthMeter" use="The 0–100 health score with a thin bar. A missing score is a dash with the reason.">
                    <div className="ds-row"><HealthMeter score={72} /><HealthMeter score={null} missing="No completed check yet" /></div>
                  </Spec>
                </div>
              )}
              {tab === "actions" && (
                <div className="ds-stack">
                  <Spec name="Button" use="One primary action per area; quiet for secondary; danger only for what can't be undone.">
                    <div className="ds-row">
                      <Button variant="primary" busy={busy} busyText="Working…" onClick={() => { setBusy(true); setTimeout(() => setBusy(false), 1200); }}>Primary action</Button>
                      <Button onClick={() => toast("Saved (sample notification)")}>Show a notification</Button>
                      <Button variant="quiet" onClick={() => setDrawer(true)}>Open a drawer</Button>
                      <Button variant="danger" onClick={() => setConfirm(true)}>Ask before deleting</Button>
                      <Button variant="danger" disabled>Disabled danger</Button>
                    </div>
                  </Spec>
                  <Spec name="IconButton" use="An action shown as a picture. Its name is required and shows as a tip on hover and focus.">
                    <div className="ds-row"><IconButton label="Search (sample)" icon={<Icon name="search" />} onClick={() => toast("Search (sample)")} /></div>
                  </Spec>
                  <Spec name="MenuButton" use="A few related options behind one button. Escape and a click outside close it.">
                    <MenuButton label="Sample menu" text="Sample menu" align="start">
                      {(close) => <div className="ds-menu"><button type="button" className="link-btn" onClick={() => { close(); toast("First option (sample)"); }}>First option</button>
                        <button type="button" className="link-btn" onClick={() => { close(); toast("Second option (sample)"); }}>Second option</button></div>}
                    </MenuButton>
                  </Spec>
                  <Spec name="Field" use="Every form control: a visible label, an optional hint and an error tied to the control.">
                    <Field label="Project name" hint="Shown in reports" error={name.length > 40 ? "40 characters at most" : null}>
                      <input value={name} onChange={(e) => setName(e.target.value)} />
                    </Field>
                  </Spec>
                </div>
              )}
              {tab === "navigation" && (
                <div className="ds-stack">
                  <Spec name="Breadcrumbs" use="Where a detail screen sits: site, area, screen. The last item is the current page.">
                    <Breadcrumbs items={[{ label: "example.com", href: "#/today" }, { label: "Analyze" }, { label: "Problems" }]} />
                  </Spec>
                  <Spec name="Tabs" use="Separate views of one subject, each linkable (this group of components uses them).">
                    <p className="faint m-0!">Use ← and → to move between the tabs above.</p>
                  </Spec>
                  <Spec name="SegmentedControl" use="Two to five ways to show the same list. Arrow keys move and choose.">
                    <SegmentedControl<"list" | "board"> label="Show as (sample)" value={view} onChange={setView}
                      options={[{ value: "list", label: "List", count: 12 }, { value: "board", label: "Board" }]} />
                  </Spec>
                  <Spec name="SectionNav" use="On this page, for long forms and reference pages. Moves focus to the section's heading.">
                    <p className="faint m-0!">The list beside this page (above it on narrow screens) is a SectionNav.</p>
                  </Spec>
                  <Spec name="Pager" use="Previous and next with the position in words, under long lists.">
                    <Pager offset={offset} limit={PAGE} count={Math.min(PAGE, SAMPLE.length - offset)} total={SAMPLE.length} onPage={setOffset} />
                  </Spec>
                </div>
              )}
              {tab === "data" && (
                <div className="ds-stack">
                  <Spec name="Stat" use="One figure with its label and change. A missing figure is a dash with the reason, never 0.">
                    <div className="stats">
                      <Stat label="Health" value={72} unit="/100" delta={{ text: "+4 since last check", good: true }} />
                      <Stat label="Open problems" value={1284} delta={{ text: "+31", good: false }} />
                      <Stat label="Field LCP" value={null} missing="no field data for this site" />
                    </div>
                  </Spec>
                  <Spec name="FilterBar" use="A search box and the common filters above a list; every active filter is a removable chip.">
                    <FilterBar label="Filter sample rows" search={{ label: "Find", placeholder: "Address", value: q, onChange: setQ }}
                      inline={[{ key: "status", label: "Status", options: [["", "Any"], ...(Object.keys(SEO_STATUS) as SeoStatus[]).map((s): [string, string] => [s, SEO_STATUS[s].label])] }]}
                      values={filters} onChange={(k, v) => setFilters({ ...filters, [k]: v })} onClear={() => { setFilters({}); setQ(""); }} />
                  </Spec>
                  <Spec name="DataTable" use="Every list of records: sortable headers, loading, empty and error states built in, cards on a phone.">
                    <DataTable<Sample> caption="Sample rows" wrapClassName="rt" columns={cols} rows={shown} rowKey={(r) => r.id} sort={sort}
                      onSort={setSort} onRowClick={(r) => setPicked(r.id)} rowProps={(r) => ({ "aria-current": r.id === picked ? "true" : undefined })}
                      empty={{ title: "No sample rows match", body: "Clear the filters above." }} />
                    {picked !== null && <p className="faint" role="status">Row {picked} chosen (sample).</p>}
                  </Spec>
                </div>
              )}
              {tab === "states" && (
                <div className="ds-stack">
                  <Spec name="Skeleton" use="While something loads. It says what is loading to screen readers.">
                    <Skeleton lines={3} label="Loading sample…" />
                  </Spec>
                  <Spec name="EmptyState" use="Nothing to show yet, with the one action that changes that.">
                    <EmptyState title="No checks yet" action={<Button variant="primary" onClick={() => { window.location.hash = "#/start"; }}>Start a check</Button>}>
                      <p>The first check takes a few minutes for a small site.</p>
                    </EmptyState>
                  </Spec>
                  <Spec name="ErrorBox" use="Something failed: what happened in plain words, and Try again when trying again can help.">
                    <ErrorBox text="Sample: the server didn't answer." onRetry={() => toast("Tried again (sample)")} />
                  </Spec>
                  <Spec name="PartialNotice" use="The data is incomplete and the reader needs to know before trusting it.">
                    <PartialNotice>Sample: 120 pages didn't answer, so their elements read Not tested.</PartialNotice>
                  </Spec>
                </div>
              )}
              {tab === "layout" && (
                <div className="ds-stack">
                  <Spec name="PageHeader" use="The top of every screen: the h1 (the menu's name), one line on what the screen is for, and its main actions.">
                    <p className="faint m-0!">The top of this page is a PageHeader. There is one per screen, so none is repeated here.</p>
                  </Spec>
                  <Spec name="Panel" use="A titled area of a screen. Its title is an h2 that names the area for screen readers.">
                    <Panel title="Sample panel" actions={<Button size="small" onClick={() => toast("Panel action (sample)")}>Action</Button>}>
                      <p className="m-0!">Panel content.</p>
                    </Panel>
                  </Spec>
                  <Spec name="Drawer" use="Details of one item beside the list it came from. Focus goes in, stays in, and comes back.">
                    <Button onClick={() => setDrawer(true)}>Open the sample drawer</Button>
                  </Spec>
                  <Spec name="ConfirmDialog" use="Before anything that can't be undone. Says exactly what goes and what stays.">
                    <Button variant="danger" onClick={() => setConfirm(true)}>Ask before deleting</Button>
                  </Spec>
                </div>
              )}
            </Tabs>
          </Panel>
        </div>
      </div>

      <Drawer title="Sample drawer" open={drawer} onClose={() => setDrawer(false)}
        footer={<><Button onClick={() => setDrawer(false)}>Close</Button><Button variant="primary" onClick={() => { setDrawer(false); toast("Done (sample)"); }}>Done</Button></>}>
        <p>Focus moved here when the drawer opened, stays inside while it's open, and returns to the button that opened it.</p>
        <Field label="A field inside the drawer"><input /></Field>
      </Drawer>
      {confirm && (
        <ConfirmDialog title="Delete the sample?" confirmText="Delete the sample" onClose={() => setConfirm(false)}
          onConfirm={() => { setConfirm(false); toast("Nothing was deleted: this is a sample."); }}>
          <p className="m-0!">This is a sample: nothing is deleted.</p>
        </ConfirmDialog>
      )}
    </div>
  );
}
