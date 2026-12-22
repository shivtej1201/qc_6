import { type ReactNode, useId, useState } from "react";

/* One filter row for a list (UI-2): a search box and the few filters people use most, the rest behind
   "More filters", and every active filter as a removable chip with "Clear all". The caller keeps the values
   (and sends them to the server); this only draws and reports changes. An empty string means "Any". */
export type FilterDef = { key: string; label: string; options: [string, string][] };

export function FilterBar({ id, label, search, inline, more = [], values, onChange, onClear, chips = [] }: {
  id?: string;
  label: string;                                        // names the group, e.g. "Filter pages"
  search?: { label: string; placeholder?: string; value: string; onChange: (v: string) => void };
  inline: FilterDef[];
  more?: FilterDef[];
  values: Record<string, string>;
  onChange: (key: string, value: string) => void;
  onClear: () => void;
  chips?: { key: string; text: string; onRemove: () => void }[];   // active values that have no select here (e.g. a topic from a link)
}) {
  const base = useId();
  const moreOn = more.filter((f) => values[f.key]).length;
  const [open, setOpen] = useState(moreOn > 0);
  const select = (f: FilterDef) => (
    <label key={f.key}><span>{f.label}</span>
      <select className="input" value={values[f.key] || ""} onChange={(e) => onChange(f.key, e.target.value)}>
        {f.options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
  );
  const active: { key: string; text: string; onRemove: () => void }[] = [
    ...[...inline, ...more].filter((f) => values[f.key]).map((f) => ({
      key: f.key,
      text: `${f.label}: ${f.options.find(([v]) => v === values[f.key])?.[1] ?? values[f.key]}`,
      onRemove: () => onChange(f.key, ""),
    })),
    ...chips,
  ];
  const searching = !!search?.value.trim();
  return (
    <div className="filterbar" id={id} role="group" aria-label={label} data-reveal>
      <div className="filters">
        {search && <label className="grow"><span>{search.label}</span>
          <input className="search" type="search" placeholder={search.placeholder} value={search.value}
            onChange={(e) => search.onChange(e.target.value)} /></label>}
        {inline.map(select)}
        {more.length > 0 && (
          <button type="button" className="btn filterbar-more-btn" aria-expanded={open} aria-controls={`${base}-more`}
            onClick={() => setOpen(!open)}>More filters{moreOn ? ` · ${moreOn}` : ""}</button>
        )}
      </div>
      {more.length > 0 && <div className="filters filterbar-more" id={`${base}-more`} hidden={!open}>{more.map(select)}</div>}
      {(active.length > 0 || searching) && (
        <ChipRow>
          {active.map((c) => (
            <button key={c.key} type="button" className="chip filter-chip" onClick={c.onRemove} aria-label={`Remove filter ${c.text}`}>
              {c.text}<span aria-hidden="true"> ✕</span></button>
          ))}
          <button type="button" className="btn small quiet" onClick={onClear}>Clear all</button>
        </ChipRow>
      )}
    </div>
  );
}

function ChipRow({ children }: { children: ReactNode }) {
  return <div className="filter-chips" aria-label="Active filters" role="group">{children}</div>;
}
