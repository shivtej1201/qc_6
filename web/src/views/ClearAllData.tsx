import { useState } from "react";
import { api } from "../api";
import { Confirm } from "../ui";

/* "Clear all data" (moved in UI-1 from the global side menu to Settings → Danger zone): the same confirmation,
   typed DELETE, the same API call and the same browser clean-up as before. */
export function ClearAllData() {
  const [open, setOpen] = useState(false);
  return (
    <section className="panel danger-zone" aria-labelledby="dz-title">
      <h2 id="dz-title">Danger zone</h2>
      <p className="dim">Erase every site, check, list, report, problem and ticket on this QC server. Sign-in accounts stay.</p>
      <button type="button" className="btn danger" onClick={() => setOpen(true)}>Clear all data…</button>
      {open && (
        <Confirm title="Clear all data?" confirmText="Clear all data" typeToConfirm="DELETE" onClose={() => setOpen(false)}
          onConfirm={async () => {
            await api.clearAllData("DELETE");
            try { Object.keys(localStorage).filter((k) => k.startsWith("qc6-") && k !== "qc6-theme").forEach((k) => localStorage.removeItem(k)); } catch { /* storage blocked */ }
            try { sessionStorage.clear(); } catch { /* storage blocked */ }
            try { if ("caches" in window) for (const k of await caches.keys()) await caches.delete(k); } catch { /* no cache storage */ }
            window.location.hash = "#/start";
            window.location.reload();
          }}>
          <p style={{ marginTop: 0 }}>This erases every site, check, URL list, report, problem and ticket from QC's database, the stored
            files (crawl data, Excel reports, screenshots) from this computer, and QC's saved data in this browser.</p>
          <p>Sign-in accounts stay. <b>It can't be undone.</b> A check that is running must be paused or cancelled first.</p>
        </Confirm>
      )}
    </section>
  );
}
