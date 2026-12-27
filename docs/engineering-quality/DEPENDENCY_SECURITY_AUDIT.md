# Dependency and security audit

| | |
|---|---|
| Date | 2026-12-27 |
| Tree audited | `main` `496a5f2`, plus the ESLint branch (PR #153) for the new dev tools |
| Tools | pip-audit 2.10.1 (OSV and PyPI advisories), `npm audit` (GitHub advisory database), pip-licenses, licence fields of `web/package-lock.json` |
| Earlier audit | `docs/security/DEPENDENCY_AUDIT_2026-12-26.md` |
| Changes made | **None to runtime dependencies.** The only additions are lint tools: Ruff (`requirements-lint.txt`, not installed by `requirements.txt`) and ESLint packages (web dev dependencies) |

## 1. Pinning

| Ecosystem | Declared | Pinned exactly | Lockfile |
|---|---:|---:|---|
| Python (`requirements.txt`) | 28 lines | 28 (`==`, some with platform markers) | none: the exact pins act as one; transitive packages float within each package's own range |
| Python lint (`requirements-lint.txt`) | 1 | 1 (`ruff==0.17.8`) | — |
| Web (`web/package.json`) | 33 direct (39 with the ESLint PR) | all | `web/package-lock.json`, installed with `npm ci` in CI |

Transitive Python packages are not locked. pip-audit resolves the tree fresh (47 packages today), so a new transitive release can change it between runs. **Proposed, not implemented:** a hash-pinned lock (`pip-compile --generate-hashes`) for reproducible installs.

## 2. Python (direct and transitive): pip-audit

```bash
pip-audit -r requirements.txt
```

Result: **47 packages, 1 known vulnerability.**

| Package / version | Advisory | Severity | Reachable in QC? | Safe upgrade | Regression risk | Action |
|---|---|---|---|---|---|---|
| pillow 13.0.0 | GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940) | per advisory (affects `PIL.ImageMath`) | **No.** QC imports only `PIL.Image` and `PIL.ImageChops`, in `qc6/domain/visual.py` (screenshot comparison); `ImageMath` is never imported or evaluated, and no user expression reaches Pillow | **None published.** 13.0.0 is the latest release on PyPI (checked 2026-12-27) | — | Keep 13.0.0; upgrade when a fixed release appears; re-run pip-audit in CI or before each release |

No other Python advisory. Unchanged since the 2026-12-26 audit.

## 3. Web (direct and transitive): npm audit

```bash
cd web
```

```bash
npm audit
```

Result on `main`: **13 vulnerable packages (4 critical, 3 high, 6 moderate), 33 advisories.** The ESLint branch gives the **same 13**, so the new lint tools add none.

| Package (installed) | Advisories (IDs) | Severity | Runtime or dev | Reachability | Safe upgrade | Action |
|---|---|---|---|---|---|---|
| react-router 6.30.6 / react-router-dom 6.30.6 | GHSA-wrjc-x8rr-h8h6, GHSA-337j-9hxr-rhxg, GHSA-7m2v-44vx-v55w, GHSA-x8j4-g9rr-8j87 | high (ReDoS), moderate | **Runtime** (in the bundle) | Low. Open redirects need untrusted input in `<Link>`/`navigate`/`redirect()`; QC's routes are its own. The `deserializeErrors` issue is SSR only, and QC is a client-only SPA. The ReDoS runs in the user's own browser on paths QC defines | 7.18.8 (**major**) | **Open PR #146** (React Router 7.18.8, future flags already on), validated in its phase; it now conflicts with `main` in `web/dist` only |
| vite 5.4.11 | 18 advisories incl. GHSA-p4f5-76q4-ffq7 (critical), GHSA-587h-7wmj-h5pm (high) | critical … low | Dev (dev server and build) | Only while `npm run dev` runs and is reachable from the network. Production serves the prebuilt `web/dist` through FastAPI; no Vite server runs | 5.4.21 patches part; 6.4.6 (**major**) clears all | PR #146 (Vite 6.4.6) |
| esbuild ≤0.24.2 (via vite) | GHSA-67mh-4wv8-2f99 | moderate | Dev | Dev server only | with vite | PR #146 |
| vitest 2.1.8, @vitest/mocker, @vitest/coverage-v8, tinypool | GHSA-9crc-q9x8-hgqq, GHSA-5xrq-8626-4rwp, GHSA-5gmw-xhrv-c9v3, GHSA-85c8-ppgw-ccpr, GHSA-82fw-gwwq-j7x9, GHSA-qxg6-89mg-rqv8 | critical, moderate | Dev (tests) | Needs the Vitest API/UI server, or a malicious site opened while it listens; CI runs `vitest run` without either | 4.1.12 (**major**) | PR #146 |
| jsdom 25.0.1, parse5 | GHSA-wp8c-jm64-5g84 | high | Dev (tests) | Test DOM only; parses QC's own components | 31.3.0 (**major**) | PR #146 |
| glob, minimatch, test-exclude (via coverage) | GHSA-3g3m-2fjr-6pw4, GHSA-g3hv-75wg-m249, GHSA-c859-jr93-m5j4 | moderate | Dev (coverage) | Coverage file matching of the repository's own paths | with vitest | PR #146 |

**Why not upgrade here:** every fix needs a major version, and **PR #146 already does exactly this work**: React Router 7.18.8, Vite 6.4.6, Vitest 4.1.12, jsdom 31.3.0, `npm audit` 13 → 0. Repeating it in this phase would create a competing change. Its only conflicts with `main` are rebuilt `web/dist` assets. To land it:
1. Merge #152 and #153.
2. Merge `main` into the #146 branch.
3. Regenerate `package-lock.json` (it then also holds the ESLint packages), rebuild `web/dist`, and run lint, tsc, Vitest and the build.

`npm audit fix` (non-major) would move Vite to 5.4.21 and coverage to 2.1.9. It leaves the critical Vite and Vitest advisories open, and it would conflict with #146, so it was not applied.

## 4. Licences

| Ecosystem | Packages | Licences | Needs review |
|---|---:|---|---|
| Python runtime (pip-licenses on a fresh `requirements.txt` install) | 48 | MIT, BSD-2/3-Clause, Apache-2.0, PSF-2.0, MIT-CMU, MIT-0, dual licences | **certifi** MPL-2.0: file-level copyleft; used unmodified, so no obligation beyond keeping its notice |
| Web, all (lockfile) | 339 (434 with ESLint) | MIT 282, ISC 19, MPL-2.0 12, Apache-2.0 7, BSD 9, BlueOak-1.0.0 6, others | **gsap** 3.12.5: GreenSock "Standard no-charge" licence, not OSI; **runtime** (view entrance animations, loaded after start-up, `web/src/motion.ts`); needs an owner/legal check that the use fits its terms. **caniuse-lite** CC-BY-4.0: build-time data only, attribution. **lightningcss** MPL-2.0: build tool only |
| Web runtime (non-dev) | 23 | MIT 21, ISC 1, gsap 1 | gsap, as above |

The ESLint packages add 95 dev packages: MIT, Apache-2.0, BSD, ISC and BlueOak, nothing copyleft. Five of them (ajv and its helpers) are marked optional peer or dev-optional in the lockfile. None ships in the bundle; the runtime set is unchanged.

No GPL, AGPL or SSPL licence was found in either ecosystem.

## 5. Recommended follow-ups

| # | Item | Status |
|---|---|---|
| 1 | Land PR #146 after the lint PRs (resolves all 13 npm advisories) | Proposed: needs the owner's merge |
| 2 | Upgrade Pillow when a release fixes GHSA-rr9w-vmjp-9cg9 | Blocked: no fix published |
| 3 | A CI job running `pip-audit -r requirements.txt` and `npm audit --omit=dev --audit-level=high` (runtime advisories fail; dev ones reported) | Proposed but not implemented |
| 4 | Hash-pinned Python lock file | Proposed but not implemented |
| 5 | Confirm the gsap licence terms for the product | Proposed: owner/legal |
