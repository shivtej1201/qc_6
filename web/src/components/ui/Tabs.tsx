import { type KeyboardEvent, type ReactNode, useId, useRef } from "react";

/* ARIA tabs (R1): one tab stop for the row; Left/Right/Home/End move between tabs and select them.
   Controlled: the caller keeps `value` (usually in the address, so a tab can be linked to). */
export type Tab = { id: string; label: string; badge?: ReactNode };

export function Tabs({ label, tabs, value, onChange, children }: {
  label: string; tabs: Tab[]; value: string; onChange: (id: string) => void; children: ReactNode }) {
  const base = useId();
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const at = Math.max(0, tabs.findIndex((t) => t.id === value));
  const move = (e: KeyboardEvent) => {
    const n = tabs.length;
    const to = e.key === "ArrowRight" ? (at + 1) % n : e.key === "ArrowLeft" ? (at - 1 + n) % n : e.key === "Home" ? 0 : e.key === "End" ? n - 1 : -1;
    if (to < 0) return;
    e.preventDefault();
    onChange(tabs[to].id);
    refs.current[to]?.focus();
  };
  return (
    <div className="tabs">
      <div role="tablist" aria-label={label} className="tablist" onKeyDown={move}>
        {tabs.map((t, i) => (
          <button key={t.id} ref={(el) => { refs.current[i] = el; }} type="button" role="tab" id={`${base}-t-${t.id}`}
            aria-selected={i === at} aria-controls={`${base}-p`} tabIndex={i === at ? 0 : -1} onClick={() => onChange(t.id)}>
            {t.label}{t.badge !== undefined && <span className="tab-badge">{t.badge}</span>}
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`${base}-p`} aria-labelledby={`${base}-t-${tabs[at]?.id}`} tabIndex={0} className="tabpanel">{children}</div>
    </div>
  );
}
