import { Suspense, lazy, useMemo, useState } from "react";
import { api, type CrawlGraph, type GraphNode, type Site } from "../api";
import { go } from "../main";
import { ErrorBox, count, useLoad } from "../ui";

/* Crawl diagrams of a check's most important pages: a force-directed map of the internal links between them, and a
   radial crawl tree (home page in the middle, one ring per click). Dot size is link strength, colour is the answer
   (fine, redirect, error) and a ring marks pages with open problems. Every dot opens its page. */

type Pos = { x: number; y: number };
const LinkTopology3D = lazy(() => import("./LinkTopology3D"));     // three.js loads only when someone opens the 3D map
const W = 760, H = 560;

function kind(n: GraphNode) {
  const s = n.status ?? 0;
  return s >= 200 && s < 300 ? "ok" : s >= 300 && s < 400 ? "redirect" : "error";
}

function radius(n: GraphNode, maxA: number) {
  return 4 + 10 * Math.sqrt(Math.max(0, n.authority || 0) / (maxA || 1));
}

/* A small, deterministic force layout: links pull, every pair pushes, a weak pull to the middle. ~150 dots in a few ms. */
function forceLayout(g: CrawlGraph): Pos[] {
  const n = g.nodes.length;
  let seed = 7;
  const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
  const p = g.nodes.map(() => ({ x: W / 2 + (rnd() - 0.5) * W * 0.6, y: H / 2 + (rnd() - 0.5) * H * 0.6 }));
  const v = g.nodes.map(() => ({ x: 0, y: 0 }));
  const k = Math.sqrt((W * H) / Math.max(n, 1)) * 0.55;
  for (let it = 0; it < 260; it++) {
    const t = 1 - it / 260;
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        let dx = p[i].x - p[j].x, dy = p[i].y - p[j].y;
        let d2 = dx * dx + dy * dy;
        if (d2 < 0.01) { dx = rnd() - 0.5; dy = rnd() - 0.5; d2 = 0.01; }
        const f = (k * k) / d2;
        v[i].x += dx * f * 0.02; v[i].y += dy * f * 0.02;
        v[j].x -= dx * f * 0.02; v[j].y -= dy * f * 0.02;
      }
    }
    for (const [a, b] of g.edges) {
      const dx = p[b].x - p[a].x, dy = p[b].y - p[a].y;
      const d = Math.sqrt(dx * dx + dy * dy) || 1;
      const f = ((d - k) / d) * 0.04;
      v[a].x += dx * f; v[a].y += dy * f; v[b].x -= dx * f; v[b].y -= dy * f;
    }
    for (let i = 0; i < n; i++) {
      v[i].x += (W / 2 - p[i].x) * 0.004; v[i].y += (H / 2 - p[i].y) * 0.004;
      const sp = Math.hypot(v[i].x, v[i].y), cap = 30 * t + 1;
      if (sp > cap) { v[i].x *= cap / sp; v[i].y *= cap / sp; }
      p[i].x = Math.min(W - 16, Math.max(16, p[i].x + v[i].x));
      p[i].y = Math.min(H - 16, Math.max(16, p[i].y + v[i].y));
      v[i].x *= 0.6; v[i].y *= 0.6;
    }
  }
  return p;
}

/* The crawl tree laid out in rings: each page sits inside its parent's slice of the circle. */
function radialLayout(g: CrawlGraph): { pos: Pos[]; rings: number } {
  const kids: number[][] = g.nodes.map(() => []);
  const roots: number[] = [];
  g.nodes.forEach((n) => (n.parent != null ? kids[n.parent].push(n.id) : roots.push(n.id)));
  const root = g.root ?? roots[0];
  const leaves = (i: number): number => (kids[i].length ? kids[i].reduce((s, c) => s + leaves(c), 0) : 1);
  const depthOf: number[] = g.nodes.map(() => 0);
  const angle: number[] = g.nodes.map(() => 0);
  const place = (i: number, a0: number, a1: number, d: number) => {
    depthOf[i] = d; angle[i] = (a0 + a1) / 2;
    const total = leaves(i);
    let a = a0;
    for (const c of kids[i]) { const span = ((a1 - a0) * leaves(c)) / total; place(c, a, a + span, d + 1); a += span; }
  };
  // The root (the home page) in the middle; pages the tree doesn't reach go on an outer ring.
  place(root, 0, Math.PI * 2, 0);
  const loose = roots.filter((r) => r !== root);
  const maxD = Math.max(1, ...depthOf);
  loose.forEach((r, i) => place(r, (i / loose.length) * Math.PI * 2, ((i + 1) / loose.length) * Math.PI * 2, maxD + 1));
  const rings = Math.max(1, ...depthOf);
  const step = (Math.min(W, H) / 2 - 24) / rings;
  return { pos: g.nodes.map((_, i) => ({ x: W / 2 + Math.cos(angle[i]) * depthOf[i] * step, y: H / 2 + Math.sin(angle[i]) * depthOf[i] * step })), rings };
}

export function CrawlDiagram({ site }: { site: Site }) {
  const d = useLoad(() => api.crawlGraph(site.id), [site.id]);
  const [view, setView] = useState<"links" | "tree" | "3d">("links");
  const [hover, setHover] = useState<number | null>(null);
  const big = useLoad(() => (view === "3d" ? api.crawlGraph(site.id, 400) : Promise.resolve(null)), [site.id, view === "3d"]);   // 3D takes up to 400 pages
  const g3 = big.data, g3err = big.error;
  const g = d.data;
  const layout = useMemo(() => {
    if (!g || !g.nodes.length) return null;
    return view === "tree" ? radialLayout(g) : { pos: forceLayout(g), rings: 0 };
  }, [g, view]);
  if (d.error) return <ErrorBox text={d.error} onRetry={d.reload} />;
  if (!g) return <p className="faint">Loading…</p>;
  if (!g.nodes.length || !layout) return null;
  const maxA = Math.max(...g.nodes.map((n) => n.authority || 0));
  const lines: [number, number][] = view === "links" ? g.edges
    : g.nodes.filter((n) => n.parent != null).map((n) => [n.parent!, n.id]);
  const near = hover == null ? null : new Set(lines.filter(([a, b]) => a === hover || b === hover).flat());
  const step = layout.rings ? (Math.min(W, H) / 2 - 24) / layout.rings : 0;
  const h = hover != null ? g.nodes[hover] : null;
  return (
    <section className="panel" aria-labelledby="st-diagram" data-reveal>
      <div className="panel-head">
        <h2 id="st-diagram">Crawl diagram</h2>
        <div className="seg" role="group" aria-label="Diagram">
          <button type="button" className={view === "links" ? "on" : ""} aria-pressed={view === "links"} onClick={() => setView("links")}>Links</button>
          <button type="button" className={view === "tree" ? "on" : ""} aria-pressed={view === "tree"} onClick={() => setView("tree")}>Crawl tree</button>
          <button type="button" className={view === "3d" ? "on" : ""} aria-pressed={view === "3d"} onClick={() => setView("3d")}>3D map</button>
        </div>
      </div>
      <p className="faint" style={{ marginTop: 0 }}>
        {view === "3d"
          ? `The ${count(g3?.nodes.length ?? g.nodes.length)} strongest pages of ${count(g.total_pages)} in 3D. Linked pages pull together, so clusters of the site stand apart.`
          : view === "links"
          ? `The ${count(g.nodes.length)} strongest pages of ${count(g.total_pages)} and the links between them. Pages that link to each other pull together.`
          : "The home page in the middle; each page hangs under a page that links to it, one ring per click. Pages these links don't reach sit on the outer ring."}
        {view === "3d" ? " Bigger balls get more link strength; a red wire shell means open problems."
          : " Bigger dots get more link strength; a ring means open problems. Select a dot to open the page."}</p>
      {!g.total_edges && <p className="warn-note">This check has no link data (it was opened from a crawl file, or its link data was
        cleared to save disk space), so the diagram shows the pages without their links.</p>}
      {view === "3d" ? (
        g3err ? <ErrorBox text={g3err} /> : !g3 ? <p className="faint">Loading the 3D map…</p> :
        <Suspense fallback={<p className="faint">Loading the 3D map…</p>}><LinkTopology3D g={g3} /></Suspense>
      ) : <div className="cd-wrap">
        <svg className="cd-svg" viewBox={`0 0 ${W} ${H}`} role="group" aria-label={view === "links" ? "Internal links diagram" : "Crawl tree diagram"}>
          {view === "tree" && Array.from({ length: layout.rings }, (_, i) => (
            <circle key={i} className="cd-ring" cx={W / 2} cy={H / 2} r={(i + 1) * step} />))}
          <g className="cd-lines" aria-hidden="true">
            {lines.map(([a, b], i) => (
              <line key={i} x1={layout.pos[a].x} y1={layout.pos[a].y} x2={layout.pos[b].x} y2={layout.pos[b].y}
                className={near && near.has(a) && near.has(b) && (a === hover || b === hover) ? "hot" : near ? "dim" : ""} />))}
          </g>
          {g.nodes.map((n, i) => {
            const r = radius(n, maxA);
            return (
              <a key={n.id} href={`#/page?url=${encodeURIComponent(n.url)}`} className={`cd-node ${kind(n)}${near && !near.has(i) && i !== hover ? " dim" : ""}`}
                aria-label={`${n.path || n.url}: ${n.status ?? "no answer"}${n.problems ? `, ${n.problems} problems` : ""}`}
                onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} onFocus={() => setHover(i)} onBlur={() => setHover(null)}
                onClick={(e) => { e.preventDefault(); go("page", { url: n.url }); }}>
                <circle cx={layout.pos[i].x} cy={layout.pos[i].y} r={r} />
                {n.problems > 0 && <circle className="cd-prob" cx={layout.pos[i].x} cy={layout.pos[i].y} r={r + 3} />}
              </a>);
          })}
        </svg>
        <div className="cd-tip" aria-live="polite">
          {h ? <><b className="mono">{h.path || h.url}</b>
            <span>{h.status ?? "No answer"} · {h.depth == null ? "not linked" : `${h.depth} click${h.depth === 1 ? "" : "s"}`} · {count(h.inlinks || 0)} links in
              {h.template ? ` · ${h.template}` : ""}{h.problems ? ` · ${h.problems} open problem${h.problems === 1 ? "" : "s"}` : ""}</span></>
            : <span className="faint">Point at a dot (or tab to it) to see the page.</span>}
        </div>
      </div>}
      <p className="st-legend" aria-hidden="true"><i className="ok" />Fine <i className="redirect" />Redirect <i className="error" />Error
        {g.total_edges != null && g.total_edges > g.edges.length ? ` · showing ${count(g.edges.length)} of ${count(g.total_edges)} links` : ""}</p>
    </section>
  );
}
