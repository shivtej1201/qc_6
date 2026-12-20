import { useId } from "react";

/* Which site the screens show (UI-1): a labelled native select in the top bar, so it works with every keyboard,
   screen reader and phone without custom listbox code. The list is the workspace's sites (GET /api/v2/sites). */
export function SiteSwitcher({ sites, value, onPick }: { sites: { id: number; primary_host: string; name?: string }[]; value?: number; onPick: (id: number) => void }) {
  const id = useId();
  if (!sites.length) return null;
  return (
    <div className="site-switch">
      <label htmlFor={id} className="sr-only">Site</label>
      <select id={id} value={value ?? ""} onChange={(e) => onPick(Number(e.target.value))} title="The site the screens show">
        {sites.map((s) => <option key={s.id} value={s.id}>{s.primary_host}</option>)}
      </select>
    </div>
  );
}
