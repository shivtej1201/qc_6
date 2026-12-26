import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import type { CrawlGraph, GraphNode } from "../api";
import { go } from "../main";
import { count } from "../ui";

/* 3D link map (three.js), loaded only when someone opens it. The same pages as the 2D diagram (the home page and the
   strongest by internal links), laid out in 3D so pages that link to each other pull together and clusters stand
   apart. Drag to turn it, scroll or pinch to zoom, point at a ball for the page, click to open it. Every page is
   also listed as a link under the canvas, so keyboards and screen readers reach the same pages. */

type V3 = [number, number, number];

function kind(n: GraphNode) {
  const s = n.status ?? 0;
  return s >= 200 && s < 300 ? "ok" : s >= 300 && s < 400 ? "redirect" : "error";
}

/** Deterministic 3D force layout: links pull, every pair pushes, a weak pull to the middle. 400 pages in well under a second. */
export function layout3d(g: CrawlGraph): V3[] {
  const n = g.nodes.length;
  let seed = 11;
  const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647) - 0.5;
  const p: V3[] = g.nodes.map(() => [rnd() * 200, rnd() * 200, rnd() * 200]);
  const k = 220 / Math.cbrt(Math.max(n, 1));
  const iters = n > 250 ? 160 : 220;
  for (let it = 0; it < iters; it++) {
    const t = 1 - it / iters;
    const d: V3[] = g.nodes.map(() => [0, 0, 0]);
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        const dx = p[i][0] - p[j][0], dy = p[i][1] - p[j][1], dz = p[i][2] - p[j][2];
        const d2 = Math.max(dx * dx + dy * dy + dz * dz, 0.5);
        const f = (k * k) / d2;
        d[i][0] += dx * f; d[i][1] += dy * f; d[i][2] += dz * f;
        d[j][0] -= dx * f; d[j][1] -= dy * f; d[j][2] -= dz * f;
      }
    }
    for (const [a, b] of g.edges) {
      const dx = p[a][0] - p[b][0], dy = p[a][1] - p[b][1], dz = p[a][2] - p[b][2];
      const dist = Math.sqrt(dx * dx + dy * dy + dz * dz) || 1;
      const f = dist / k;
      d[a][0] -= dx * f; d[a][1] -= dy * f; d[a][2] -= dz * f;
      d[b][0] += dx * f; d[b][1] += dy * f; d[b][2] += dz * f;
    }
    for (let i = 0; i < n; i++) {
      for (let c = 0; c < 3; c++) d[i][c] -= p[i][c] * 0.05;
      const len = Math.hypot(d[i][0], d[i][1], d[i][2]) || 1;
      const cap = Math.min(len, 12 * t + 0.5);
      for (let c = 0; c < 3; c++) p[i][c] += (d[i][c] / len) * cap;
    }
  }
  if (g.root != null && p[g.root]) {                       // home page in the middle
    const r = p[g.root];
    const o: V3 = [r[0], r[1], r[2]];
    for (const q of p) { q[0] -= o[0]; q[1] -= o[1]; q[2] -= o[2]; }
  }
  return p;
}

function cssColor(name: string, fallback: string) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

export default function LinkTopology3D({ g }: { g: CrawlGraph }) {
  const host = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<number | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const el = host.current;
    if (!el || !g.nodes.length) return;
    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    } catch {
      setFailed(true);
      return;
    }
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    const canvas = renderer.domElement;
    canvas.className = "lt-canvas";
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", `3D map of the ${g.nodes.length} strongest pages and ${g.edges.length} links between them. The pages are listed as links below.`);
    el.appendChild(canvas);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(50, 1, 1, 5000);
    const controls = new OrbitControls(camera, canvas);
    controls.enableDamping = !reduce;
    controls.autoRotate = !reduce;
    controls.autoRotateSpeed = 0.6;

    const pos = layout3d(g);
    // fit the camera to the graph: aim at its centre, back off until its bounding sphere fills the view
    const c = pos.reduce((acc, q) => [acc[0] + q[0] / pos.length, acc[1] + q[1] / pos.length, acc[2] + q[2] / pos.length] as V3, [0, 0, 0] as V3);
    const span = Math.max(30, ...pos.map((q) => Math.hypot(q[0] - c[0], q[1] - c[1], q[2] - c[2]))) + 12;
    const dist = span / Math.sin(THREE.MathUtils.degToRad(camera.fov / 2)) * 1.05;
    camera.position.set(c[0], c[1] + dist * 0.2, c[2] + dist * 0.98);
    controls.target.set(c[0], c[1], c[2]);

    const colours = { ok: new THREE.Color(cssColor("--good", "#1b6650")), redirect: new THREE.Color(cssColor("--medium", "#7a4d00")),
      error: new THREE.Color(cssColor("--critical", "#a3301c")) };
    const ink = new THREE.Color(cssColor("--text", "#14202a"));
    scene.add(new THREE.AmbientLight(0xffffff, 1.4));
    const sun = new THREE.DirectionalLight(0xffffff, 1.6);
    sun.position.set(1, 2, 3);
    scene.add(sun);

    // links: one LineSegments for all of them
    const lp = new Float32Array(g.edges.length * 6);
    g.edges.forEach(([a, b], i) => { lp.set(pos[a], i * 6); lp.set(pos[b], i * 6 + 3); });
    const lineGeo = new THREE.BufferGeometry();
    lineGeo.setAttribute("position", new THREE.BufferAttribute(lp, 3));
    const lineMat = new THREE.LineBasicMaterial({ color: ink, transparent: true, opacity: 0.16 });
    scene.add(new THREE.LineSegments(lineGeo, lineMat));

    // pages: one instanced sphere mesh, size = link strength
    const maxA = Math.max(...g.nodes.map((n) => n.authority || 0)) || 1;
    const ballGeo = new THREE.SphereGeometry(1, 18, 12);
    const ballMat = new THREE.MeshStandardMaterial({ roughness: 0.45, metalness: 0.05 });
    const balls = new THREE.InstancedMesh(ballGeo, ballMat, g.nodes.length);
    const m = new THREE.Matrix4();
    g.nodes.forEach((n, i) => {
      const r = 2.2 + 7 * Math.sqrt(Math.max(0, n.authority || 0) / maxA);
      m.makeScale(r, r, r).setPosition(pos[i][0], pos[i][1], pos[i][2]);
      balls.setMatrixAt(i, m);
      balls.setColorAt(i, colours[kind(n)]);
    });
    scene.add(balls);

    // open problems: a thin red wire shell around the ball (the 2D diagrams use a dashed ring)
    const shellMat = new THREE.MeshBasicMaterial({ color: colours.error, wireframe: true, transparent: true, opacity: 0.55 });
    const withProblems = g.nodes.map((n, i) => [n, i] as const).filter(([n]) => n.problems > 0);
    if (withProblems.length) {
      const shells = new THREE.InstancedMesh(new THREE.SphereGeometry(1, 10, 6), shellMat, withProblems.length);
      withProblems.forEach(([n, i], k) => {
        const r = 3.6 + 7 * Math.sqrt(Math.max(0, n.authority || 0) / maxA);
        m.makeScale(r, r, r).setPosition(pos[i][0], pos[i][1], pos[i][2]);
        shells.setMatrixAt(k, m);
      });
      shells.raycast = () => {};                             // pointing goes to the page ball inside
      scene.add(shells);
    }

    const ray = new THREE.Raycaster();
    const pointer = new THREE.Vector2();
    let hovered: number | null = null;
    let down: { x: number; y: number } | null = null;
    const pick = (e: PointerEvent): number | null => {
      const b = canvas.getBoundingClientRect();
      pointer.set(((e.clientX - b.left) / b.width) * 2 - 1, -((e.clientY - b.top) / b.height) * 2 + 1);
      ray.setFromCamera(pointer, camera);
      const hit = ray.intersectObject(balls, false)[0];
      return hit?.instanceId ?? null;
    };
    const onMove = (e: PointerEvent) => {
      const i = pick(e);
      if (i !== hovered) { hovered = i; setHover(i); canvas.style.cursor = i == null ? "grab" : "pointer"; controls.autoRotate = !reduce && i == null; }
    };
    const onDown = (e: PointerEvent) => { down = { x: e.clientX, y: e.clientY }; };
    const onUp = (e: PointerEvent) => {
      if (!down || Math.hypot(e.clientX - down.x, e.clientY - down.y) > 5) { down = null; return; }   // a drag, not a click
      down = null;
      const i = pick(e);
      if (i != null) go("page", { url: g.nodes[i].url });
    };
    canvas.addEventListener("pointermove", onMove);
    canvas.addEventListener("pointerdown", onDown);
    canvas.addEventListener("pointerup", onUp);

    const resize = () => {
      const w = el.clientWidth, h = Math.min(Math.max(320, w * 0.68), window.innerHeight * 0.7);
      renderer.setSize(w, h, false);
      canvas.style.width = `${w}px`;
      canvas.style.height = `${h}px`;
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
    };
    resize();
    const ro = new ResizeObserver(resize);
    ro.observe(el);

    let frame = 0;
    const tick = () => { controls.update(); renderer.render(scene, camera); frame = requestAnimationFrame(tick); };
    tick();

    return () => {
      cancelAnimationFrame(frame);
      ro.disconnect();
      canvas.removeEventListener("pointermove", onMove);
      canvas.removeEventListener("pointerdown", onDown);
      canvas.removeEventListener("pointerup", onUp);
      controls.dispose();
      scene.traverse((o) => {
        const mesh = o as THREE.Mesh;
        mesh.geometry?.dispose?.();
        const mat = mesh.material as THREE.Material | THREE.Material[] | undefined;
        if (Array.isArray(mat)) mat.forEach((x) => x.dispose()); else mat?.dispose?.();
      });
      renderer.dispose();
      canvas.remove();
    };
  }, [g]);

  const h = hover != null ? g.nodes[hover] : null;
  if (failed) return <p className="warn-note">This browser can't draw 3D (WebGL is off or unavailable). The Links and Crawl tree diagrams show the same pages.</p>;
  return (
    <div className="lt-wrap">
      <div className="lt-stage" ref={host} />
      <div className="cd-tip" aria-live="polite">
        {h ? <><b className="mono">{h.path || h.url}</b>
          <span>{h.status ?? "No answer"} · {h.depth == null ? "not linked" : `${h.depth} click${h.depth === 1 ? "" : "s"}`} · {count(h.inlinks || 0)} links in
            {h.template ? ` · ${h.template}` : ""}{h.problems ? ` · ${h.problems} open problem${h.problems === 1 ? "" : "s"}` : ""}</span></>
          : <span className="faint">Drag to turn, scroll or pinch to zoom, point at a ball to see the page, click it to open it.</span>}
      </div>
      <details className="lt-list">
        <summary>The {g.nodes.length} pages in this map, as a list</summary>
        <ol>
          {g.nodes.map((n) => (
            <li key={n.id}><a href={`#/page?url=${encodeURIComponent(n.url)}`}>{n.path || n.url}</a>
              <span className="faint"> {n.status ?? "no answer"} · {count(n.inlinks || 0)} links in{n.problems ? ` · ${n.problems} open problems` : ""}</span></li>))}
        </ol>
      </details>
    </div>
  );
}
