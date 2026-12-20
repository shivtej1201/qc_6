import { useState } from "react";
import {
  Breadcrumbs, Button, DataTable, Drawer, EmptyState, Field, PageHeader, Panel, PartialNotice, RUN_STATUS, SEO_STATUS,
  SeoStatusBadge, Skeleton, Stat, StatusBadge, Tabs, useToast, type Column, type RunStatus, type SeoStatus,
} from "../components/ui";

/* The design system as a working page (revamp R1, #/design, reachable through quick jump). Every control here does
   what it says; tests/test_e2e_shell.py runs axe, overflow and keyboard checks on it at every supported width.
   The sample rows below are labelled as samples on the page: this screen shows components, not site data. */

const COLOURS: [string, string][] = [
  ["--ground", "Page"], ["--surface", "Panel"], ["--surface-2", "Raised"], ["--line", "Lines"], ["--ink", "Text"],
  ["--ink-2", "Secondary text"], ["--ink-3", "Quiet text"], ["--measure", "Primary (teal)"], ["--marker", "Accent (amber)"],
  ["--critical", "Critical"], ["--high", "High"], ["--medium", "Medium"], ["--low", "Low"], ["--good", "Good"],
];

type Sample = { id: number; url: string; status: SeoStatus; pages: number | null };
const SAMPLE: Sample[] = [
  { id: 1, url: "/sample/a", status: "FAIL", pages: 12 },
  { id: 2, url: "/sample/b", status: "PASS", pages: 3 },
  { id: 3, url: "/sample/c", status: "NOT_TESTED", pages: null },
  { id: 4, url: "/sample/d", status: "WARNING", pages: 40 },
];

export function DesignSystemView() {
  const toast = useToast();
  const [tab, setTab] = useState("status");
  const [drawer, setDrawer] = useState(false);
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const cols: Column<Sample>[] = [
    { key: "url", header: "Address", cell: (r) => <span className="mono">{r.url}</span>, sortValue: (r) => r.url },
    { key: "status", header: "Status", cell: (r) => <SeoStatusBadge status={r.status} />, sortValue: (r) => r.status },
    { key: "pages", header: "Pages", numeric: true, cell: (r) => (r.pages === null ? "—" : r.pages), sortValue: (r) => r.pages },
  ];
  return (
    <div className="view">
      <PageHeader title="Design system" lede="The tokens and components every CrawlPulse screen is built from. Sample values only; no site data." />

      <Panel title="Colour tokens">
        <div className="ds-grid">
          {COLOURS.map(([v, l]) => (
            <div key={v} className="ds-swatch"><i style={{ background: `var(${v})` }} aria-hidden="true" /><span>{l}<code>{v}</code></span></div>
          ))}
        </div>
      </Panel>

      <Panel title="Components" className="ds-panel">
        <Tabs label="Component groups" value={tab} onChange={setTab}
          tabs={[{ id: "status", label: "Status" }, { id: "actions", label: "Actions" }, { id: "data", label: "Data" }, { id: "states", label: "States" }]}>
          {tab === "status" && (
            <div className="ds-stack">
              <p className="section-label">SEO statuses</p>
              <div className="ds-row">{(Object.keys(SEO_STATUS) as SeoStatus[]).map((s) => <SeoStatusBadge key={s} status={s} />)}</div>
              <p className="section-label">Check statuses</p>
              <div className="ds-row">{(Object.keys(RUN_STATUS) as RunStatus[]).map((s) => <StatusBadge key={s} tone={RUN_STATUS[s].tone} label={RUN_STATUS[s].label} />)}</div>
              <p className="section-label">Navigation</p>
              <Breadcrumbs items={[{ label: "example.com", href: "#/today" }, { label: "Analyze" }, { label: "Problems" }]} />
            </div>
          )}
          {tab === "actions" && (
            <div className="ds-stack">
              <div className="ds-row">
                <Button variant="primary" busy={busy} busyText="Working…" onClick={() => { setBusy(true); setTimeout(() => setBusy(false), 1200); }}>Primary action</Button>
                <Button onClick={() => toast("Saved (sample notification)")}>Show a notification</Button>
                <Button variant="quiet" onClick={() => setDrawer(true)}>Open a drawer</Button>
                <Button variant="danger" disabled>Disabled danger</Button>
              </div>
              <Field label="Project name" hint="Shown in reports" error={name.length > 40 ? "40 characters at most" : null}>
                <input value={name} onChange={(e) => setName(e.target.value)} />
              </Field>
            </div>
          )}
          {tab === "data" && (
            <div className="ds-stack">
              <div className="stats">
                <Stat label="Health" value={72} unit="/100" delta={{ text: "+4 since last check", good: true }} />
                <Stat label="Open problems" value={1284} delta={{ text: "+31", good: false }} />
                <Stat label="Field LCP" value={null} missing="no field data for this site" />
              </div>
              <DataTable caption="Sample rows" columns={cols} rows={SAMPLE} rowKey={(r) => r.id} />
            </div>
          )}
          {tab === "states" && (
            <div className="ds-stack">
              <Skeleton lines={3} label="Loading sample…" />
              <EmptyState title="No checks yet" action={<Button variant="primary" onClick={() => { window.location.hash = "#/start"; }}>Start a check</Button>}>
                <p>The first check takes a few minutes for a small site.</p>
              </EmptyState>
              <PartialNotice>Sample: 120 pages didn't answer, so their elements read Not tested.</PartialNotice>
            </div>
          )}
        </Tabs>
      </Panel>

      <Drawer title="Sample drawer" open={drawer} onClose={() => setDrawer(false)}
        footer={<><Button onClick={() => setDrawer(false)}>Close</Button><Button variant="primary" onClick={() => { setDrawer(false); toast("Done (sample)"); }}>Done</Button></>}>
        <p>Focus moved here when the drawer opened, stays inside while it's open, and returns to the button that opened it.</p>
        <Field label="A field inside the drawer"><input /></Field>
      </Drawer>
    </div>
  );
}
