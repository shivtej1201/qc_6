// App-wide state (Zustand): the site being shown, the colour theme, the side menu width, and the two overlays
// (Ctrl+K quick jump and the phone menu). Site and theme are kept in localStorage under the
// same keys QC has always used, so nothing saved before this change is lost.
import { create } from "zustand";
import { localStorageGet, localStorageSet } from "./api";

type Theme = "light" | "dark" | null;

export type AppState = {
  siteId: number | null;
  theme: Theme;
  palette: boolean;
  menu: boolean;
  compact: boolean;               // the side menu collapsed to icons (wide screens; remembered as qc6-rail)
  setCompact: (c: boolean) => void;
  pickSite: (id: number) => void;
  toggleTheme: () => void;
  setTheme: (t: Theme) => void;   // null = follow the system (remembered as "system")
  setPalette: (open: boolean) => void;
  setMenu: (open: boolean) => void;
};

const savedTheme = (): Theme => {
  const t = localStorageGet("qc6-theme");
  return t === "light" || t === "dark" ? t : null;
};

export const useApp = create<AppState>((set, get) => ({
  siteId: Number(localStorageGet("qc6-site")) || null,
  theme: savedTheme(),
  palette: false,
  menu: false,
  compact: localStorageGet("qc6-rail") === "compact",
  setCompact: (c) => { localStorageSet("qc6-rail", c ? "compact" : "full"); set({ compact: c }); },
  pickSite: (id) => { localStorageSet("qc6-site", String(id)); set({ siteId: id }); },
  toggleTheme: () => {
    const cur = get().theme || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    const next = cur === "dark" ? "light" : "dark";
    localStorageSet("qc6-theme", next);
    set({ theme: next });
  },
  setTheme: (t) => { localStorageSet("qc6-theme", t || "system"); set({ theme: t }); },
  setPalette: (open) => set({ palette: open }),
  setMenu: (open) => set({ menu: open }),
}));
