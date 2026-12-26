# Dependency and security audit, 2026-12-26 (release hardening)

Scope: `main` at `c34f7ea` (all pending work merged), the web app's npm dependencies and the Python requirements.
Earlier security work (SEC-1, `SEC-1_SECURITY_REMEDIATION_DESIGN.md`) is unchanged and still applies.

## 1. Web app (npm)

`npm audit` on `main` before the fix: **13 advisories** (4 critical, 3 high, 6 moderate). `npm audit --omit=dev`
(what ships in `web/dist`): **2** (react-router, react-router-dom).

| Package (version on `main`) | Ships? | Advisories | Fixed by |
|---|---|---|---|
| react-router / react-router-dom 6.30.6 | **yes** | GHSA-x8j4-g9rr-8j87 (high: ReDoS in `matchPath` / `matchRoutes`), GHSA-wrjc-x8rr-h8h6 (open redirect, backslash in `<Link>` / `useNavigate`), GHSA-7m2v-44vx-v55w (open redirect, tab in `redirect()`), GHSA-337j-9hxr-rhxg (SSR error hydration) | react-router **7.18.8** |
| vite 5.4.11 | no (dev server, build) | GHSA-p4f5-76q4-ffq7 (critical: network-exposed dev server RCE), 15 more (server.fs.deny bypasses, launch-editor on Windows, esbuild dev-server read) | vite **6.4.6** |
| vitest / @vitest/coverage-v8 2.1.8 | no (tests) | GHSA-9crc-q9x8-hgqq, GHSA-5xrq-8626-4rwp (critical: API / UI server), tinypool GHSA-5gmw-xhrv-c9v3, GHSA-85c8-ppgw-ccpr (critical), @vitest/mocker, glob, minimatch, test-exclude | vitest **4.1.12** |
| jsdom 25.0.1 | no (tests) | parse5 GHSA-wp8c-jm64-5g84 (high: DoS) | jsdom **31.3.0** |

### Is React Router 7 necessary?
Yes. 6.30.6 is the last 6.x release, and every fixed range starts at 7.18.0 or 7.18.3. No 6.x patch exists, and an
`overrides` entry cannot move a 6.x line to a fixed version.

### Which advisories apply to QC?
* GHSA-x8j4-g9rr-8j87 (ReDoS in route matching) **applies**: every navigation runs `matchRoutes`.
* The two open-redirect advisories need app code that passes user-controlled paths to `<Link>`, `useNavigate` or
  `redirect()`. QC navigates only to its own fixed paths, so the exposure is low, but the vulnerable code ships.
* GHSA-337j-9hxr-rhxg needs server rendering; QC is a client-only hash-router app, so it does not apply.

All four are fixed by the upgrade, whether or not they apply.

### Result (pull request #146)
* **`npm audit`: 0 vulnerabilities** (all dependencies, dev included); `--omit=dev`: 0.
* No suppression and no `overrides`; only version changes.
* React Router 7: QC had already opted into every v7 future flag on 6.x. The upgrade changes the package name and the
  import, and drops the now-default flags. Every route was then checked at desk and phone width, in light and dark,
  by the browser tests (75 passed).

## 2. Python (`requirements.txt`)

`pip-audit -r requirements.txt` (PyPI vulnerability data, 2026-12-26): **1 known vulnerability**.

| Package | Advisory | Fixed version | Applies to QC? |
|---|---|---|---|
| pillow 13.0.0 | GHSA-rr9w-vmjp-9cg9 / CVE-2026-137940: `ImageMath` integer divide or modulo of `INT32_MIN` by `-1` overflows and crashes the process (needs a crafted mode-`I` TIFF **and** an `ImageMath` divide or modulo) | **none published** (13.0.0 is the latest release) | **No.** QC imports only `PIL.Image` and `PIL.ImageChops` (`qc6/domain/visual.py`), and no code calls `ImageMath`; checked by `grep -rn ImageMath qc6 engine scripts`: no matches |

Action: none possible now. Move to the fixed Pillow as soon as one is published; until then the advisory does not
reach QC's code paths.

## 3. Security protections re-checked on the final code
| Protection | Evidence |
|---|---|
| SSRF / private networks: private, loopback, link-local and metadata addresses refused, including numeric shorthand (`127.1`, `0x7f.1`, `2130706433`) parsed without DNS (#144) | `tests/test_safe_net.py`, `tests/test_url_scope.py`, `tests/test_host_origin_guard.py` pass on Linux, macOS and Windows CI |
| Spreadsheet formula injection: CSV values starting `= + - @`, tab, CR, LF (also after spaces) get an apostrophe; XlsxWriter books never store strings as formulas | `tests/test_sheet_safe.py`, `tests/test_xlsx_check.py` |
| Browser image evidence never reclassifies a finding (`overrides_finding: false`) | `tests/test_image_render.py::test_the_browser_view_never_reclassifies_a_finding` |
| Vite dev server: out-of-root file requests refused | checked on Vite 6.4.6: `/@fs/etc/passwd` → 403 |
| No secrets in the repository or in these changes | the new files hold no keys, tokens or passwords; test databases use local URLs only |
