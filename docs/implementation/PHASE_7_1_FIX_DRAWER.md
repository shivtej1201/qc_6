# Phase 7.1: the Problems fix drawer no longer widens the page or scrolls away

Workstream P7.1 of `docs/plans/PHASE_7_IMPLEMENTATION_PLAN.md`. Base: `main` `62cc034`.

## Cause (measured on `main`)

The fix drawer (`FixDrawer`, `web/src/views/Fixes.tsx`) was rendered inside the page, not in the fixed
`.drawer-layer` the shared `Drawer` uses. Two `.drawer` rules in the same cascade layer applied to it:
- the older `app.css` rule: `position: fixed`;
- the `components.css` rule: `position: absolute`, plus the `drawer-in` animation.

`components.css` is imported later, so the panel was **absolutely positioned against the document**. That had two
effects:

1. **The overflow.** While the entrance slide (`translateX(24px)`) ran, the panel stuck out past the right edge, and
   the page could scroll sideways by up to 24 px. Two entrance animations moved the panel at the same time:
   - the CSS `drawer-in` (0.2 s);
   - a GSAP `slideIn` (0.3 s), which loads lazily and can start late on a slow machine.

   That is the intermittent `test_every_screen_is_responsive` failure on macOS CI.
2. **The drift.** A mouse-wheel scroll over the dimmed backdrop scrolled the page *and the panel with it* (from
   768 px up, where the backdrop is visible beside the panel).

The Tickets and Schedules drawers use the shared `Drawer` in the fixed layer and had neither problem.

## Change

| File | Change |
|---|---|
| `web/src/views/Fixes.tsx` | The backdrop and panel render inside `div.drawer-layer`, portalled to `document.body`, as the shared `Drawer` does. The GSAP slide on the panel is removed (owner decision D1); the CSS `drawer-in` stays. The GSAP backdrop fade stays. Focus, Escape, close button, `aria-modal` and labels are unchanged |
| `web/src/styles/components.css` | `.drawer-layer` gets `overflow: hidden`. It clips only the layer's own viewport-sized children, so no other overflow on the page is hidden. The three properties the old `app.css` rule gave **every** drawer (22 px padding, 4 px gap, `overflow-y: auto`) move onto `.drawer`, so every drawer looks as before |
| `web/src/styles/app.css` | The duplicate legacy `.drawer` / `.drawer-back` rule is removed (TD-08) |
| `web/src/styles/responsive.css` | The 24 px touch-target rule for links in lists and for selects was scoped to `main`. The fix drawer is now outside `<main>`, so it is named there too (`.fix-drawer`), and keeps the targets it had |
| `web/src/main.tsx` | Behind the quick jump (Ctrl+K), `.drawer-layer` goes inert with the rest of the page. Before, the fix drawer was inside `<main>` and went inert with it |
| `web/dist/*` | Rebuilt |
| `tests/test_e2e_ui.py` | New `test_drawers_never_widen_or_leave_the_page`: the fix drawer at 5 widths × 2 CPU rates; the schedule and ticket drawers at 390 and 1024 px with 6× throttling; reduced motion; inert behind the quick jump |

### Differences from the plan

- **Shared drawer styles.** The plan proposed a `.fix-drawer` modifier for the old `app.css` padding. Measuring showed
  that rule also applied to the shared drawers (Tickets, Schedules, Design system). So the properties moved onto
  `.drawer` itself. A modifier would have changed those drawers.
- **Two more pieces of the fix drawer's `<main>` context, kept.** Moving it out of `<main>` would otherwise have lost
  two things it had there:
  - the 24 px touch targets (found by comparing screenshots: the example-page links shrank from 24 to 17 px tall);
  - inert behind the quick jump.

  Both are now kept explicitly.

## Results

### Probe on the 10K data

Fix, ticket and schedule drawers at 320, 390, 768, 1024 and 1440 px, with normal CPU and 6× CPU throttling. Every
animation frame is sampled for 1 s after the click; then the page gets a 600 px wheel scroll over the backdrop.

| Fix drawer | Before (`main`) | After |
|---|---|---|
| Max sideways overflow | **24 px** at every width and both CPU rates | **0 px** in every frame |
| Last overflowing frame | 242–261 ms (normal CPU), 428–578 ms (6× throttled) | none |
| Panel top after the wheel scroll (768–1440 px) | **−600 px** (moved with the page) | 0 px |

The ticket and schedule drawers were 0 px and 0 drift before and after, in all 20 of their combinations.

- **Computed style:** every drawer's padding, gap, width, position, shadow, border and background are unchanged. The
  only differences are invisible: the panel's z-index inside the layer, and an identity transform GSAP used to leave
  behind.
- **Screenshots:** the drawers open at all five widths match `main`. The remaining differences are below the
  anti-aliasing threshold (no pixel differs by more than 16 of 255).

### Tests

- **New test, on `main`'s build:** fails, with "sideways overflow per frame: max 24 px" at every width. On this
  branch it passes.
- **Repeat runs:** the new test and the existing `test_every_screen_is_responsive` run together 10 times in a row on
  this branch. The responsive test keeps its 400 ms drawer sample. Results are in the PR.
- **Full suites:** the full backend suite, Vitest, type-check and build ran on the final commit. Results are in the PR.

### A second intermittent failure in the responsive test (on `main` too), fixed in the test

The first repeat runs exposed another intermittent failure in `test_every_screen_is_responsive`, unrelated to the
drawer: at 320 px on Insights, with the download menu open, "small target `th-sort` (52x24)".

- **It happens on `main`.** Run on its own: `main` failed 1 of 3 times, this branch 3 of 3. Together with the new
  test, this branch failed 6 of 9 runs. The higher rate on the branch in this small sample is **not explained**:
  nothing in this change touches Insights, its table or GSAP's reveal.
- **Cause, measured.**
  - The buttons are 24 px tall (`min-height: 24px`).
  - The audit can run during the last frame of the screen's GSAP reveal (`translateY(0.012px)`, opacity 0.9988).
  - About 4,095 px down the page, `getBoundingClientRect` then returns **23.999756 px**, which the check compared
    with a strict `< 24`.
- **Fix: the threshold is now 24 − 1/128 px.** Layout sizes come in 1/64 px steps, so a real size under 24 px is at
  most 23.984 px.
  - Checked: a 23 px and a 23.984 px button are still flagged; 24 px is not.
  - The 23.9998 px case is no longer flagged.

  This is a precision fix, not a looser rule.

## Not changed / limitations

- **Page behind a drawer still scrolls.** It does on wheel, as it does for the shared drawers. The drawer no longer
  moves with it. Locking the page scroll is a behaviour change, not made (decision D1b).
- **Shared drawers' selects.** The selects in the Schedules drawer measure 23.5 px tall, just under the 24 px target
  that `main select` gives selects in the page. This was already the case on `main` and is unchanged here, so the
  drawer looks the same. (The ticket drawer has no selects.) Possible follow-up: extend the target rule to
  `.drawer select`.
- **Microsoft Edge / Safari.** Not tested; Chromium only, as in the rest of the e2e suite.

## Rollback

Revert the PR. It changes the front end only (no data, API or settings).
