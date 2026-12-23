// GSAP motion (design spec §6): every tween lives in a per-view gsap.context and is reverted when the view unmounts;
// prefers-reduced-motion turns tweens into instant sets; live refreshes never replay entrance animations.
import { useLayoutEffect, useRef, type RefObject } from "react";

type Gsap = typeof import("gsap").gsap;

// what the entrance tweens set; clearing only these leaves any style the element was given (clearProps "all" wiped it)
const ANIMATED = "opacity,visibility,transform";

export const reducedMotion = () => typeof window !== "undefined" && typeof window.matchMedia === "function"
  && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/* GSAP is not in the start-up bundle (Phase 1 budget, DESIGN.md §7): it loads on its own once the page has loaded,
   and never for people who prefer reduced motion. Until it has arrived an animation is simply skipped: the element is
   shown as it is, never held hidden, so a slow or failed load cannot hide content. */
let G: Gsap | null = null;
let loading: Promise<Gsap> | null = null;
export function loadMotion(): Promise<Gsap> {
  if (!loading) {
    loading = import("gsap").then((m) => (G = m.gsap));
    loading.catch(() => { loading = null; });     // a failed load is retried at the next animation; nothing waits on it
  }
  return loading;
}
const motion = (): Gsap | null => {
  if (reducedMotion()) return null;
  // before the page has loaded, leave the start-up requests alone: the load listener below fetches GSAP then
  if (!G && document.readyState === "complete") void loadMotion().catch(() => null);
  return G;
};
if (typeof window !== "undefined" && typeof document !== "undefined" && !reducedMotion()) {
  const start = () => { void loadMotion().catch(() => null); };
  if (document.readyState === "complete") window.setTimeout(start, 0);
  else window.addEventListener("load", start, { once: true });
}

/** Fade/rise the view, then stagger its [data-reveal] children (max 8). Runs once per mount. */
export function useViewMotion<T extends HTMLElement>(deps: unknown[] = []): RefObject<T> {
  const ref = useRef<T>(null);
  useLayoutEffect(() => {
    const el = ref.current;
    const gsap = motion();
    if (!el || !gsap) return;
    const ctx = gsap.context(() => {
      // opacity, not autoAlpha: autoAlpha starts at visibility:hidden, which takes the new screen's controls out of the
      // Tab order until the fade ends, so a quick Tab after changing screens would skip past them
      gsap.fromTo(el, { opacity: 0, y: 8 }, { opacity: 1, y: 0, duration: 0.28, ease: "power2.out", clearProps: ANIMATED });
      const items = Array.from(el.querySelectorAll("[data-reveal]")).slice(0, 8);
      if (items.length) gsap.fromTo(items, { opacity: 0, y: 10 }, { opacity: 1, y: 0, duration: 0.32, stagger: 0.04, ease: "power2.out", delay: 0.05, clearProps: ANIMATED });
    }, el);
    return () => ctx.revert();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return ref;
}

/** Count a number from its previous value to the new one. */
export function countTo(el: HTMLElement | null, to: number, format: (n: number) => string = (n) => String(Math.round(n))) {
  if (!el) return;
  const from = Number(el.dataset.v ?? to);
  el.dataset.v = String(to);
  const gsap = motion();
  if (!gsap || from === to) { el.textContent = format(to); return; }
  const o = { v: from };
  gsap.to(o, { v: to, duration: 0.6, ease: "power1.out", onUpdate: () => { el.textContent = format(o.v); } });
}

export function flash(el: Element | null) {
  const gsap = motion();
  if (!el || !gsap) return;
  gsap.fromTo(el, { backgroundColor: "var(--measure-soft)" }, { backgroundColor: "transparent", duration: 0.6, clearProps: "backgroundColor" });
}

export function slideIn(el: Element | null, backdrop: Element | null) {
  const gsap = motion();
  if (!gsap) return;
  // opacity, not autoAlpha: autoAlpha starts at visibility:hidden, and a hidden dialog can't take focus when it opens
  if (el) gsap.fromTo(el, { x: 24, opacity: 0 }, { x: 0, opacity: 1, duration: 0.3, ease: "power3.out" });
  if (backdrop) gsap.fromTo(backdrop, { autoAlpha: 0 }, { autoAlpha: 1, duration: 0.25 });
}

export function fadeText(el: Element | null) {
  const gsap = motion();
  if (!el || !gsap) return;
  gsap.fromTo(el, { autoAlpha: 0.2 }, { autoAlpha: 1, duration: 0.2 });
}
