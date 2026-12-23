# CrawlPulse design system

> **Status: approved by the owner on 23 December 2026 (Phase 0 review).** It is the standard for every screen. UI-1 … UI-4 implemented it on top of the R1 system (`docs/revamp/DESIGN_SYSTEM.md`); Phase 1 removed the last R1 token aliases and fixed the cascade (below). Changes to this document need the owner's approval.

**Product:** CrawlPulse — Unified SEO Intelligence & Website Quality Platform. QC5 and QC6 capabilities live in one product, one navigation and one visual language.

**Where it lives:**

| What | Where |
|---|---|
| Tokens | `web/src/styles/tokens.css` (the single source) |
| Components | `web/src/components/ui/*` |
| Component CSS | `web/src/styles/components.css` |
| Living reference | `#/design` (Design system screen) |

---

## 1. Direction: "Signal"

A precise instrument for reading a website. The product's job is to turn a crawl into a short, trustworthy list of things to do. The design serves that job:

| Principle | Meaning in practice |
|---|---|
| **Readings first** | Numbers, statuses and URLs are the content. Chrome (panels, borders, headers) recedes. Figures are set in a tabular mono, so columns line up. |
| **One signal colour** | Teal (`--signal`, the R1 `--measure`) marks the primary action, the active route, focus and "the system is working". Amber (`--marker`) is the single accent for "look here". Everything else is neutral. |
| **Colour carries state, never decoration** | Severity and status colours appear only on statuses, always with a word and a shape. There are no gradients, glass, glow, 3D or decorative illustrations on working screens. |
| **Dense, calm, predictable** | 8 px rhythm, a fixed content width, the same page header everywhere, tables as the main surface. Cards appear only where a figure needs a frame. |
| **Depth by layering, not shadows** | Ground → surface → raised. Shadows only on floating layers (menus, dialogs, drawers, toasts). |
| **Motion explains, then gets out of the way** | 120–200 ms state transitions (open, close, sort, toast). No entrance choreography on data. All motion is off with `prefers-reduced-motion`. |

What this rules out (from the brief): generic AI-dashboard looks, gradients, glassmorphism, rounded-card soup, oversized empty hero sections, random accents, heavy animation.

---

## 2. Tokens

**Naming.** Tokens are semantic (role), never literal (`--blue-500`). The R1 aliases (`--ink*`, `--measure*`, `--shadow`, `--display`, `--body`) were removed in Phase 1; use `--text*`, `--signal*`, `--e-2` and `--sans`.

**Cascade.** The app's stylesheets (`app.css`, `components.css`, `responsive.css`, in that order) sit in the CSS layer `components`, below Tailwind's `utilities` layer (`web/src/styles/tailwind.css`). A utility class therefore wins over a hand-written rule without `!`; do not add `!` (important) to utilities.

### 2.1 Colour: light theme (dark is designed separately, §2.2)

| Token | Role | Value |
|---|---|---|
| `--ground` | app background | `#F4F6F7` (cooler and more neutral than R1's paper) |
| `--surface` | panels, tables | `#FFFFFF` |
| `--surface-2` | table header, hover, inset | `#EEF1F3` |
| `--surface-3` | selected row, pressed | `#E3E8EB` |
| `--line` | hairlines | `#DCE2E6` |
| `--line-strong` | inputs, dividers that must show | `#B9C3C9` (≥ 3:1 against `--surface`, WCAG 1.4.11) |
| `--text` | primary text | `#121C24` |
| `--text-2` | secondary text | `#45545E` |
| `--text-3` | tertiary, captions | `#5C6B74` (AA on `--surface` and `--surface-2`) |
| `--signal`, `--signal-ink`, `--signal-soft` | primary action, active, focus | `#0A716C` / `#FFFFFF` / `#DDF1EF` (R1 values, already AA-validated) |
| `--marker`, `--marker-soft` | the one accent | `#D99A1E` / `#FBEFD5` (R1) |
| `--critical` `--high` `--medium` `--low` `--good` | severity | R1 values, unchanged. The reports use the same values. |
| `--viz-1 … --viz-3` | chart series | R1 `--viz-new` / `--viz-done` / `--viz-back`, validated with the dataviz validator |

### 2.2 Colour: dark theme

The dark theme is chosen value by value, not inverted:
- ground `#0E1418`, surface `#141C21`, surface-2 `#1A242A`, surface-3 `#22303A`;
- line `#27333B`, line-strong `#3C4B55`;
- text `#E6EDEF` / `#A6B4BA` / `#8D9CA3`;
- signal `#3CC4BB` (ink `#06201E`).

Severity and viz colours keep their R1 dark values.

**Rule:** before UI-1 merges, every new or changed pair is checked with axe (both themes) and the chart series with `validate_palette.js` (light and dark). Any value that fails is re-stepped, never waived.

### 2.3 Typography

| Role | Family | Notes |
|---|---|---|
| UI and headings | **Instrument Sans** (400/500/600) | One sans for everything. Bricolage Grotesque, the R1 display face, is retired (D-UI-2): it reads as playful and costs a font download. |
| Data | **JetBrains Mono** (400/500) | URLs, status codes, counts in tables, rule codes. Tabular numbers. |
| Fonts are self-hosted | `web/src/styles/fonts/*.woff2` (bundled by Vite into `/assets`, OFL licences alongside) | Before UI-1 they loaded from Google Fonts. That needed the internet, sent every visit to Google, and logged a CSP console error on every screen (see the audit). Self-hosting is a static-asset change, not an npm dependency (D-UI-3). The CSP now allows fonts and styles from `'self'` only (`qc6/api/app.py`). |

Type scale (px / line height). Nothing is under 12 px; `tests/test_e2e_responsive.py` keeps guarding that.

| Token | Size | Use |
|---|---|---|
| `--fs-xs` | 12 / 16 | captions, table meta, badges |
| `--fs-sm` | 13 / 18 | **table body, form controls (default density)** |
| `--fs-md` | 14 / 20 | body text |
| `--fs-lg` | 16 / 24 | panel titles (h2) |
| `--fs-xl` | 20 / 28 | section headings |
| `--fs-2xl` | 24 / 32 | page title (h1) |
| `--fs-kpi` | 28 / 32 mono | headline figures |

Weights: 400 body, 500 labels and table headers, 600 titles. Letter-spacing −0.01em on ≥ 20 px. Small-caps labels in mono, as R1 uses for KPI labels, are kept only for KPI labels.

### 2.4 Spacing, radius, elevation, layers, motion

| Token group | Values |
|---|---|
| Spacing (`--sp-*`) | 4 · 8 · 12 · 16 · 20 · 24 · 32 · 48 (R1, unchanged) |
| Radius | `--r-xs` 3 (badges) · `--r-sm` 4 (inputs, buttons) · `--r-md` 6 (panels, tables) · `--r-lg` 8 (dialogs, drawers) · `--r-pill` for status pills only. Tighter than R1 (6–12) to look less "card-soft". |
| Elevation | `--e-0` none (in-page) · `--e-1` `0 1px 2px rgb(0 0 0 / .06)` (sticky headers, popovers) · `--e-2` `0 12px 32px -12px rgb(18 28 36 / .28)` (dialog, drawer, toast). Panels use a border, not a shadow. |
| Layers | R1 `--z-*`, unchanged |
| Motion | `--t-fast` 120 ms (hover, press) · `--t-med` 200 ms (open/close) · `--ease` `cubic-bezier(.2,.0,.0,1)`. Both are 0 with reduced motion (as R1 does). |
| Density | `--row-h` 36 px (compact, default for data tables) / 44 px (comfortable). A per-browser preference, applied to tables only. |
| Content width | `--content-max` 1440 px for data screens, 880 px for forms and settings |
| Focus | `--focus-ring: 2px solid var(--signal)` with a 2 px offset, never removed. Visible on every interactive element (WCAG 2.4.7 / 2.4.11). |

### 2.5 Iconography

- One set: **lucide-react**, already a dependency.
- Sizes: 16 px in controls, 18 px in navigation, 1.75 stroke.
- Icons always sit next to a text label, except in icon buttons, which must have an `aria-label` and a tooltip.
- A single `Icon` map (`ui.tsx` today) is the only entry point, so a screen can't pick an off-set icon.

---

## 3. Components

All components live in `web/src/components/ui/`. ✓ = exists from R1 (extended); ＋ = new.

| Component | Contract |
|---|---|
| ✓ `Button` | `variant` primary / secondary / quiet / danger; `size` sm / md; `busy`; `icon`. Always a real `<button type="button">`. One primary per page header. |
| ＋ `IconButton` | Requires `label` (becomes `aria-label` + tooltip). |
| ✓ `Field` + ＋ `Input`, `Select`, `Textarea`, `Checkbox`, `Switch`, `RadioGroup` | Visible label, hint, error (`aria-describedby`, `aria-invalid`), react-hook-form compatible. Validation messages say what to do. |
| ＋ `FilterBar` | One row: search + up to 3 inline filters + "More filters" popover + active-filter chips + "Clear". Replaces the five different filter layouts found in the audit. State lives in the URL query (shareable, back-button safe). |
| ＋ `SegmentedControl` | For 2–5 mutually exclusive views (List/Board, All/Broken/…), with counts. Keyboard: arrow keys. |
| ✓ `Tabs` | Page-level sections; scrollable with edge fade and arrow buttons when they overflow (fixes the cut-off "Danger zon" tab on phones). |
| ✓ `DataTable` (+ `Pager`) | Sticky header, sortable columns (`aria-sort`), server or client sorting, column alignment rules (text left, numbers right in mono), row selection where an action exists, density, labelled cards ≤ 767 px, built-in loading / empty / error. **Every list over 100 rows paginates or virtualises.** |
| ＋ `StatusBadge` family | One badge per meaning: `SeverityBadge` (bar + word), `SeoStatusBadge` (shape + word, R1), `RunStatusBadge`, `HttpStatus` (mono code, coloured by class). Problems rows show **one** combined status, not two stacked pills. |
| ✓ `Stat` / ＋ `KpiStrip` | A row of figures, one emphasised. `null` → "—" plus a reason, never 0. Optional delta vs previous check, only where the API provides it. |
| ✓ `PageHeader` | Breadcrumbs (from the shell) · h1 = the navigation label · one-line description · primary + secondary actions · optional context (check picker). |
| ✓ `Panel` | `<section>` with an h2. Header slot for actions. Panels never nest. |
| ✓ `Drawer` | Detail of a row (problem, page, ticket). Focus-trapped, Escape closes, `inert` behind. Width 560 / full on phones. |
| ＋ `Dialog` / ✓ `ConfirmDialog` | Destructive actions: name the object, the consequence, and the typed confirmation where data is lost (as "Clear all data" does today). |
| ✓ `Toast` | Polite live region. Errors stay until dismissed; success clears after 5 s. |
| ＋ `Tooltip` | Hover and focus; never the only place information lives. |
| ＋ `Popover` / `Menu` | Account menu, theme menu, download menu, "More filters". Roving focus, Escape. |
| ✓ `EmptyState`, `Skeleton`, `ErrorBox`, `PartialNotice` | Empty says why and offers the one action. Skeletons match the final layout (no jump). Errors keep the retry. Partial data is labelled. |
| ＋ `Chart` primitives | `BarChart`, `LineChart`, `StackedBar`, `Sparkline` in plain SVG (no chart library). Axis with units; tooltip on hover and focus; legend for ≥ 2 series; "Show as table" toggle (exists today on Insights); empty state when there are fewer than 2 points ("The trend appears after the next check"), never a single giant bar. |
| ＋ `SiteSwitcher` | Top-bar combobox listing the workspace's sites (existing `/api/v2/sites`). |
| ＋ `CodeBlock` / `Url` | Mono, wraps long URLs at `/`, copy button. |

**Rules for screens:**
1. No `style={{…}}` for layout or colour. The audit counted ~400 inline style objects in `views/`. Layout uses the component props, or Tailwind utilities that map to the tokens.
2. No hand-written `<table>`. Use `DataTable`.
3. Every screen uses `PageHeader`, and its h1 equals its navigation label.

---

## 4. Application shell

```
┌──────────┬──────────────────────────────────────────────────────────────┐
│ ◉ Crawl- │ [site ▾ example.com]  Breadcrumb / Path        [⌕ Search ⌘K] [◐] [👤]│  top bar 52 px
│   Pulse  ├──────────────────────────────────────────────────────────────┤
│          │ Page title                                  [secondary] [Primary]│
│ OVERVIEW │ One-line description · check #12 ▾                           │
│ ▣ Command│ ─────────────────────────────────────────────────────────── │
│ ▣ Sites  │ content (max 1440, 24 px gutters; 16 px on phones)          │
│ CRAWL …  │                                                              │
│ ANALYZE …│                                                              │
│ …        │                                                              │
│ [«]      │                                                              │
└──────────┴──────────────────────────────────────────────────────────────┘
```

**Sidebar (240 px ↔ 72 px):** (72 px matches the existing icon rail at 901–1200 px; the collapse toggle is offered above 1200 px)
- A collapse toggle, remembered (zustand + `localStorage`, the existing store).
- Tooltips on icons when collapsed.
- Active route marked with a signal bar plus `aria-current="page"`.
- Counts only where the API gives them (open problems).
- Groups:

  | Group | Screens |
  |---|---|
  | Overview | Command Center · Sites |
  | Crawl | New crawl · Live crawl · Queue · Schedules · History |
  | Intelligence | SEO health · SEO report · Pages · Links · Images · Performance |
  | Work | Problems · Tickets |
  | Reports | Reports · Email summary |
  | Data | Search growth · Log files · Journeys · Data explorer · Custom search |
  | Settings | Settings · Connections · Account · Design system |

- **Every existing route keeps its address (`#/view`)**. Labels change, addresses don't.
- Phones: a drawer from the menu button plus the existing bottom tab bar (Check · Problems · Tickets · More).
- "Clear all data…" moves out of the global sidebar footer into Settings → Danger zone.

**Top bar:**

| Element | Behaviour |
|---|---|
| Site switcher | Today the site can only be changed on the Sites screen. |
| Breadcrumbs | |
| Global search | The existing Quick jump palette, Ctrl/⌘ K and "/" |
| Theme menu | System / Light / Dark: the existing `qc6-theme` mechanism, moved from the sidebar footer |
| Account menu | Local sign-in only: Your account, Sign out |
| Notifications | **None.** There is no notification API; a bell would be a fake control. Recorded as a backend gap. |

**Page header:** the same on every screen (component `PageHeader`).

---

## 5. Data visualisation rules

Follows the dataviz method (`validate_palette.js` for colours).

- **Only plot what the API returns.** No synthetic trend lines, no placeholder charts.
- One axis per chart, units on the axis, values in mono. Gridlines are `--line`; axes are `--text-3`.
- Bars: 4 px rounded data end, 2 px gap between segments. Lines: 2 px, markers ≥ 8 px.
- A legend for ≥ 2 series, plus direct labels when there are ≤ 4.
- Hover and keyboard-focus tooltips. A table view for every chart.
- With fewer than 2 checks, show the figure and the sentence "The trend appears after the next check", not a chart.
- Health score dimensions always appear in the fixed order Technical 35 · Links 25 · Content 20 · Performance 10 · Security 10, as `qcv6-health-2.0` defines them. The UI never recomputes a score.

---

## 6. Accessibility (WCAG 2.2 AA)

- Semantic landmarks (`header`, `nav`, `main`), one h1 per screen, a skip link (exists).
- Keyboard: everything reachable; roving focus in tabs, segmented controls and menus; Escape closes layers; focus returns to the opener.
- Visible focus ring everywhere (`--focus-ring`). Targets ≥ 24 × 24 px (2.5.8), as already guarded by the E2E suite.
- Status never by colour alone (word + shape). Live regions for toasts and long-running progress.
- Contrast: text ≥ 4.5:1, large text and UI parts ≥ 3:1, in both themes, verified with axe on every route.
- `prefers-reduced-motion`: no transitions. `forced-colors`: badges keep their shapes and borders.

---

## 7. Performance budgets

| Budget | Target | Measured (Phase 1, 23 Dec 2026) |
|---|---|---|
| Initial JS (gzip) | ≤ 150 KB | 126 kB (394 kB raw). GSAP (28 kB) loads after the page's load event; the sign-in screens are their own chunk |
| Route code | lazy-loaded per screen (`React.lazy`) | every screen except New check and the Command Center, which are the start-up screens |
| Tables | ≤ 100 rows rendered without paging or virtualisation | Problems shows 50 a page with a pager; Links and Crawl queue page by 100. The Problems board still loads 500 fixes (Phase 2) |
| Fetching | one cache key per endpoint and parameters, shared between components | `useLoad` can share a key (8 calls do); most screens still use a per-mount key with `staleTime: 0` |
| Animation | CSS transitions; gsap only where it already exists, or removed | GSAP for screen entrances and counters only, never for people who prefer reduced motion |
