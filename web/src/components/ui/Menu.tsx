import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { cn } from "../../lib/utils";

/* A button that opens a small panel (UI-1): the display menu, the account menu. The panel is a labelled group, not an
   ARIA menu, because it holds radios and switches as well as links. Escape, a click outside and moving to another screen close it; focus goes
   into the panel when it opens and back to the button when it closes. */
export function MenuButton({ label, icon, text, children, className, align = "end" }: {
  label: string; icon?: ReactNode; text?: ReactNode; children: (close: () => void) => ReactNode; className?: string; align?: "start" | "end" }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const btn = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const close = (refocus = true) => { setOpen(false); if (refocus) btn.current?.focus(); };
  useEffect(() => {
    if (!open) return;
    const first = panel.current?.querySelector<HTMLElement>("button, a[href], input, select, [tabindex]:not([tabindex='-1'])");
    first?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node;
      if (!panel.current?.contains(t) && !btn.current?.contains(t)) close(false);
    };
    const onNav = () => close(false);                         // a new screen: the panel belongs to the old one
    document.addEventListener("keydown", onKey, true);
    document.addEventListener("mousedown", onDown);
    window.addEventListener("hashchange", onNav);
    return () => { document.removeEventListener("keydown", onKey, true); document.removeEventListener("mousedown", onDown);
      window.removeEventListener("hashchange", onNav); };
  }, [open]);
  return (
    <div className={cn("menu", className)}>
      <button ref={btn} type="button" className={cn("btn small quiet menu-btn", !text && "icon-only")} aria-label={text ? undefined : label}
        title={text ? undefined : label} aria-expanded={open} aria-controls={id} onClick={() => (open ? close() : setOpen(true))}>
        {icon}{text}
      </button>
      {open && (
        <div ref={panel} id={id} className={cn("menu-panel", align === "start" && "start")} role="group" aria-label={label}>
          {children(() => close())}
        </div>
      )}
    </div>
  );
}
