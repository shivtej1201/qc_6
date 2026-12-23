# CrawlPulse QC V6 design system (revamp R1)

> **Historical (R1).** The current, approved standard is [`DESIGN.md`](../../DESIGN.md) ("Signal"). The R1 token names below were removed in Phase 1: `--ink*` is now `--text*`, `--measure*` is `--signal*`, `--shadow` is `--e-2`, `--display` and `--body` are `--sans`.

**Where it lives:**
- tokens: `web/src/styles/tokens.css`;
- components: `web/src/components/ui/` (import from `components/ui`);
- component styles: `web/src/styles/components.css`;
- the working reference page: **`#/design`** (open it with quick jump, Ctrl K → "Design system").

**Direction: "Survey instrument"** (`docs/blueprint/DESIGN_SPEC.md` §5):
- paper ground, ink text, one teal measuring colour, readings in mono;
- colour carries state, never decoration;
- dense but calm: no gradients, glass, 3D or decorative motion on working screens.

## 1. Tokens

| Group | Tokens | Notes |
|---|---|---|
| Surfaces | `--ground` `--surface` `--surface-2` `--line` | page, panel, raised, hairlines |
| Text | `--ink` `--ink-2` `--ink-3` | all pass WCAG AA on `--surface` in both themes |
| Brand | `--measure` (teal) `--measure-soft` `--measure-ink`, `--marker` (amber) `--marker-soft` | one primary, one accent. Light `--measure` is `#0A716C` (was `#0B7A75`): text in it now passes AA on every light surface, including `--measure-soft` (4.98:1; it was 4.42:1, caught by axe on Search growth) |
| Severity | `--critical` `--high` `--medium` `--low` `--good` | unchanged; reports use the same values |
| Status | `--st-pass` `--st-warn` `--st-fail` `--st-nt` `--st-na` `--st-run` `--st-info` | map onto severity and ink; always shown with a word and a shape |
| Charts | `--viz-new` `--viz-done` `--viz-back` | validated with the dataviz palette validator (light and dark) |
| Type | `--display` Bricolage Grotesque · `--body` Instrument Sans · `--mono` JetBrains Mono; `--fs-xs` 12 … `--fs-3xl` 30 | nothing under 12 px |
| Spacing | `--sp-1` 4 … `--sp-8` 48 | 4 px steps |
| Radius | `--r-sm` 6 · `--r-md` 8 · `--r-lg` 10 · `--r-xl` 12 · `--r-pill` | |
| Layers | `--z-sticky` `--z-dock` `--z-rail` `--z-drawer` `--z-overlay` `--z-toast` | |
| Motion | `--t-fast` 0.12 s · `--t-med` 0.22 s | 0 s with reduced motion |

**Themes:**
- Light and dark are each a chosen set of values, not an automatic inversion.
- "System" follows the operating system.
- Light and Dark are explicit choices, remembered in `localStorage` (`qc6-theme`) and applied as `html[data-theme]`.
- The picker sits at the bottom of the side menu.

**Tailwind:** the tokens are exposed to Tailwind's `@theme` (`bg-surface`, `text-ink-2`, `font-mono`, `rounded-lg`, …), so utility classes and hand-written rules share the same values. Preflight stays off.

## 2. Components

All of them render the class names the screens already use (`.btn`, `.panel`, `.head`, `.table-wrap`, `.pill`), so moving a screen onto them changes nothing visually by accident.

| Component | Guarantees |
|---|---|
| `Button` | always a real `<button type="button">`; `variant` primary / quiet / danger; `busy` disables it, sets `aria-busy`, keeps its size; `busyText` for "Preparing…" |
| `StatusBadge`, `SeoStatusBadge`, `RunStatusBadge` | a word + a shape + a colour (circle pass, triangle warning, square fail, dashed ring not tested, bar not applicable); a `reason` is read after the label and shown on hover; Not tested is never presented as a pass |
| `Stat` | one figure and its label; `value={null}` shows "—" with the reason (never 0); optional delta, good or bad |
| `PageHeader`, `Panel` | h1 + lede + actions; panels are `<section>`s named by a real `<h2>` |
| `Breadcrumbs` | `nav` "Breadcrumb", ordered list, the last item is `aria-current="page"` and not a link |
| `DataTable`, `Pager` | caption; sortable headers are buttons with `aria-sort`; server sorting via `sort`/`onSort` for large data, client sorting for small data, missing values last; every cell carries `data-label`, so at ≤ 767 px rows become labelled cards; built-in loading, error and empty states |
| `Drawer` | modal dialog with a name; focus goes in, stays in (Tab wraps), Escape closes, focus returns to the opener; the page behind is `inert` |
| `Tabs` | ARIA tabs, one tab stop, ←/→/Home/End |
| `Field` | visible label, hint and error wired with `aria-describedby` / `aria-invalid`; works with react-hook-form |
| `Skeleton`, `EmptyState`, `PartialNotice` | loading announced once; empty says why and offers the one action; partial data is labelled so it's never read as complete |
| `SegmentedControl` | 2–5 ways to show one list: toggle buttons (`aria-pressed`) in a named group, one tab stop, ←/→/Home/End; optional counts |
| `FilterBar` | search box, the common filters inline, the rest behind More filters; every active filter is a removable chip with Clear all |
| `MenuButton`, `IconButton` | a labelled panel (not an ARIA menu) that closes on Escape, a click outside or a new screen; icon buttons need a name, shown as a tip |
| `HealthMeter`, `HttpStatus` | the 0–100 score as a number with a decorative bar (a missing score is a dash with the reason); an HTTP answer as a status badge |
| `SectionNav` | "On this page" for long forms (Settings, Connections) and the design page; buttons that scroll to a section and move focus to its heading |
| `useToast` / `ConfirmDialog` / `ErrorBox` | existing pieces. Toasts now use a permanent live region, so every message is announced. |

The living reference is the **Design system** screen (`#/design`, Settings › Design system): every component above,
working, with a line on when to use it, plus the colour, type and spacing tokens (UI-4).

## 3. Shell

**Side menu.** The groups follow the product areas: Overview · Crawl · Analyze · Act & share · Tools · Settings.
- Every address from before (`#/view`) is unchanged.
- Nothing is collapsed under "More tools" any more.
- R2 adds Projects, R4 SEO Intelligence, R6 Reports.

**App bar** (above 900 px): breadcrumbs (site / area / screen) and Search (the quick-jump palette).
- At 900 px and below, the phone top bar shows the screen and "site · area" instead.
- Between 901 and 1200 px the side menu stays a 72 px icon rail, as before.

**Retired** (owner decision D-R3): the glass and Corbel theme layers and the dev-only Corbel demo component. No feature depended on them.

## 4. Tests

| Test | What it covers |
|---|---|
| `web/src/components/ui/__tests__/primitives.test.tsx` (vitest, jsdom) | each guarantee above |
| `tests/test_e2e_shell.py` (Playwright) | shell and design page at 320 / 375 / 768 / 1024 / 1366 px in light and dark: axe, overflow, 12 px text / 24 px targets, breadcrumbs, every old screen still in the menu, theme persistence, retired themes gone, drawer and tabs by keyboard |
| Existing E2E suites | unchanged and still required: `test_e2e_ui`, `test_e2e_responsive`, `test_e2e_seo_status`, … |
