import { useRef, type KeyboardEvent } from "react";
import { cn } from "../../lib/utils";

/* 2–5 mutually exclusive views (UI-1). Toggle buttons (aria-pressed) in a labelled group with one tab stop:
   ←/→/Home/End move and choose. Counts, when given, follow the label. */
export type Segment<T extends string> = { value: T; label: string; count?: number | string | null };

export function SegmentedControl<T extends string>({ label, value, options, onChange, className }: {
  label: string; value: T; options: Segment<T>[]; onChange: (v: T) => void; className?: string }) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const idx = Math.max(0, options.findIndex((o) => o.value === value));
  const move = (e: KeyboardEvent) => {
    const n = options.length;
    const to = e.key === "ArrowRight" ? (idx + 1) % n : e.key === "ArrowLeft" ? (idx - 1 + n) % n : e.key === "Home" ? 0 : e.key === "End" ? n - 1 : -1;
    if (to < 0) return;
    e.preventDefault();
    onChange(options[to].value);
    refs.current[to]?.focus();
  };
  return (
    <div className={cn("seg", className)} role="group" aria-label={label} onKeyDown={move}>
      {options.map((o, i) => (
        <button key={o.value} ref={(el) => { refs.current[i] = el; }} type="button" aria-pressed={o.value === value}
          tabIndex={i === idx ? 0 : -1} onClick={() => onChange(o.value)}>
          {o.label}{o.count !== undefined && o.count !== null ? <>{" "}<span className="seg-count">· {o.count}</span></> : null}
        </button>
      ))}
    </div>
  );
}
