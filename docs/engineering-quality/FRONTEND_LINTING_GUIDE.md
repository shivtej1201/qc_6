# Frontend linting guide

| | |
|---|---|
| Tools | ESLint 10.17.0 (flat config), typescript-eslint 8.77.0, eslint-plugin-react-hooks 7.1.1, eslint-plugin-react-refresh 0.5.8, `@eslint/js` 10.0.1, `globals` 17.15.1; all exact-pinned **dev** dependencies |
| Configuration | `web/eslint.config.js` |
| Script | `npm run lint` (in `web/`) = `eslint . --max-warnings 225` |
| CI | step **Web app lint** in the Linux Python 3.12 job, after the build and before the Vitest run |
| Compatibility | TypeScript stays 5.6.3 (typescript-eslint supports >= 4.8.4 < 6.1); React 18.3; Vite 5.4. ESLint 10 needs Node ^20.19, ^22.13 or >= 24; CI uses Node 22. No runtime dependency was added or changed: the lockfile gained 95 dev packages and no existing package changed version (checked by comparing the lockfiles) |
| Status | **Tested and verified**: 0 errors, 225 warnings; `tsc --noEmit` clean, Vitest 97 passed, production build unchanged |

## 1. Run it locally

```bash
cd web
```

```bash
npm ci
```

```bash
npm run lint
```

To lint one file: `npx eslint src/views/Sitemaps.tsx`. ESLint can fix some findings with `npx eslint --fix <file>`; review the diff.

No formatter (Prettier or similar) is introduced, so no file is reformatted.

## 2. Rules

| Source | Level |
|---|---|
| `@eslint/js` recommended | error |
| typescript-eslint `recommended` (not the type-checked set, which needs a full program build) | error, except `no-explicit-any` (warn) |
| `@typescript-eslint/no-unused-vars` | error; `_`-prefixed names allowed, as `tsc`'s `noUnusedParameters` already allows |
| `react-hooks/rules-of-hooks` | error |
| `react-hooks/exhaustive-deps` | warn (plugin default) |
| The React Compiler checks of react-hooks 7 (`set-state-in-effect`, `immutability`, `refs`, `purity` …) | warn: the project does not use the React Compiler |
| `react-refresh/only-export-components` (Vite preset, constant exports allowed) | warn |

**The warning cap.** `--max-warnings 225` makes CI fail when a change adds a warning. When warnings are fixed, lower the number in `web/package.json` in the same pull request, so it never rises again.

## 3. Baseline when it was introduced (`main` `496a5f2`)

With every rule at its recommended level, the 86 linted files gave **163 errors and 63 warnings**. They were reviewed by group:

| Rule | Count | Review | Now |
|---|---:|---|---|
| `@typescript-eslint/no-explicit-any` | 127 | 57 are `catch (e: any)` reading `e.title` / `e.detail`; 11 `Record<string, any>`; 9 `any[]`; 50 others (mostly API payloads) | warn; plan below |
| `react-refresh/only-export-components` | 43 | files that export a component and helpers (for example `Sitemaps.tsx` exports `bytes`); affects hot reload during development only | warn |
| `react-hooks/set-state-in-effect` | 28 | loading and reset state set in effects; the established pattern of the app's `useLoad` era | warn |
| `react-hooks/exhaustive-deps` | 19 | deliberately narrowed dependency lists (for example a reload keyed on the site id only); each needs individual review, since adding a dependency can cause refetch loops | warn |
| `react-hooks/immutability` | 5 | after a save, the screen writes the returned settings back into the `site` object it was given (`site.settings = out.settings`) so the parent shows them without a reload | warn |
| `react-hooks/refs` | 2 | the "latest callback" ref pattern in `Drawer` and `Menu` (`close.current = onClose`) | warn |
| `react-hooks/incompatible-library` | 1 | `react-hook-form`'s `watch()` in `Mail.tsx`; only matters for the React Compiler | warn |
| `@typescript-eslint/no-unused-vars` | 1 | `_` parameter in `SchedulesView`, deliberately unused | allowed by the `_` convention |

**Errors now: 0. Warnings: 225**, every one in a group above. None was found to be a runtime defect, so no component was changed: rewriting these patterns without a reproduced bug would change behaviour for no proven gain.

## 4. Remediation plan (proposed, not implemented)

Each step is a separate pull request that lowers `--max-warnings` and runs Vitest, the e2e suite and the build.

1. **`catch (e: any)` (57).** Add one helper in `api.ts`, for example `errorText(e: unknown): { title: string; detail: string }`, and use it in every catch. Removes about 45% of the warnings with one tested function.
2. **`Record<string, any>` and `any[]` (20).** Replace with the existing API types or `unknown`.
3. **`exhaustive-deps` (19).** Review each effect; add the dependency or document the narrowing with a one-line comment.
4. **Writing back into `site` (5).** Replace with an `onSaved(settings)` callback or a query invalidation, with a test that the parent shows the saved settings.
5. **`only-export-components` (43).** Move shared helpers to `*.ts` modules when those files are next changed.
6. **React Compiler checks.** Revisit only if the project adopts the React Compiler.
