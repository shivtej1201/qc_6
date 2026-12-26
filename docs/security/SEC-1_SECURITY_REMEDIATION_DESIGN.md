# SEC-1 Security Remediation — Phase 1: Deep Audit, Validation & Implementation Design

| | |
|---|---|
| Status | **Design only — awaiting owner approval.** No application code, schema, migration or dependency has been changed. |
| Baseline | `main` @ `62d94a20b6f11a5fc9c1d6b5f8a3dc5ec4207320` (merge of PR #89) |
| Branch | `docs/sec-1-design` (local only; not pushed) |
| Date | 2026-12-20 |
| Method | Static trace of every finding from UI → API → authorisation → service → worker/client → network → output, plus isolated local reproductions (loopback servers, throwaway PostgreSQL on 127.0.0.1:5440, `httpx.MockTransport`). No external service was attacked; no production data was touched. |

---

## 1. Executive summary

All seven reported findings (SEC-01 … SEC-07) were **confirmed by local reproduction**. The investigation found **three more** (SEC-08, SEC-09, SEC-10) and one dependency risk (DEP-1). Two severities differ from the original report: SEC-05 goes up (Low → Medium) and SEC-03 is wider than reported.

| ID | Title | Severity | Status | Unit |
|---|---|---|---|---|
| SEC-06 | Dev auth (no header = workspace owner) is the default, and Docker publishes it on `0.0.0.0` | **High** | Confirmed | 1E |
| SEC-10 | No Host-header check → DNS rebinding reaches the local API from any web page | **High** | Confirmed (TestClient; not browser-tested) | 1E |
| SEC-04 | Integrations: a viewer can run any integration against any URL, including IndexNow submissions that use the server's key | **High / Medium** | Confirmed | 1C |
| SEC-01 | Page-weight check follows redirects to internal addresses and leaks their size | Medium | Confirmed | 1A |
| SEC-05 | Inspector fetch has a DNS-rebinding gap (full-read SSRF) | Medium (was Low) | Confirmed | 1D |
| SEC-08 | Integration fetcher has the same rebinding gap as SEC-05 | Medium | Confirmed by code; same mechanism as SEC-05 | 1D |
| SEC-02 | Ops ticket workbook stores attacker-influenced text as live formulas | Medium | Confirmed | 1B |
| SEC-03 | Many CSV exports do not neutralise formula prefixes (wider than reported) | Medium | Confirmed | 1B |
| SEC-09 | CSRF in dev mode: cross-site form POST to body-less endpoints | Medium | Confirmed | 1E |
| SEC-07 | Site identity ignores a trailing dot on stored hosts → duplicate sites | Low | Confirmed | 1F |
| DEP-1 | Pillow 12.3.0 has 42 advisories (fixed in 13.0.0); frontend dev tooling has 9 npm advisories | Medium (low exposure) | Confirmed by scanner | Owner decision |

Every fix fits the existing architecture: no migration, no schema change, no new service, no crawler or scoring change. All SSRF fixes reuse the existing guard (`engine/qcv5/crawler/safe_net.py`); no second SSRF implementation is proposed.

**Verdict: READY WITH CONDITIONS** (see §14 for the decisions needed and §15 for the acceptance gates).

---

## 2. Verified repository baseline

| Check | Result |
|---|---|
| `origin/main` | `62d94a2` — "Merge pull request #89 from shivtej1201/hotfix/revert-pr-88"; nothing newer |
| PR #88 conflict markers | Gone (#89 restores the tree of `89805ba` exactly) |
| CI on `62d94a2` | wheels ✅ · test ✅ · macos ✅ |
| Pre-merge regression (same tree) | 1,821 passed, 0 failed, 0 skipped (21 min); tsc 5.6.3 OK; vitest 26 passed; vite build matches the committed `web/dist` |
| Post-merge smoke | 32 migrations applied; imports OK; worker runs; `/api/v2/worker`, `/api/v2/lists`, `/` → 200 |
| Open PRs | #72 only (unrelated, has conflicts) |
| **Branch protection on `main`** | **Not enabled.** `GET /repos/shivtej1201/qc_6/branches/main` → `protected: false`; `…/protection` → 404 "Branch not protected"; rulesets → `[]` |
| Existing security tests | `tests/test_safe_net.py`, `tests/test_auth.py`, `tests/test_local_auth.py` (89 test files in total). **None** cover integrations, page weight, spreadsheet escaping, Host/Origin checks or trailing-dot identity. |

---

## 3. Security findings register

Each entry gives: the path, the root cause, the reproduction (local, isolated), the existing tests, who can exploit it, and the impact.

### SEC-01 — Page-weight redirect SSRF (Medium, confirmed)

- **Path:** crawl run → `qc6/workers/coverage.py:545-548` → `qc6/page_weight.measure()` (`qc6/page_weight.py:90`) → inner `one()` → `client.head(…, follow_redirects=True)` / `client.stream(…)`.
- **Root cause:**
  - `is_safe_url` is checked only on the *first* URL (`page_weight.py:112`).
  - The `httpx.AsyncClient` at `page_weight.py:145` has no `safe_transport`, so redirect hops and connections are unchecked.
  - `DEFAULTS["check"] = True`, so this runs on every crawl that measures page weight.
- **Reproduction** (`sec1_repro/repro_ssrf.py`; 127.0.0.2 plays a "public" host and 127.0.0.3 an internal one):
  - A single redirect and a 3-hop redirect chain both reached the internal host: `HEAD 127.0.0.3:18765/latest/meta-data` was logged twice.
  - The internal response size was recorded (`bytes: 6`), so the size leaks into reports.
  - Controls: direct private, `[::1]` and `169.254.169.254` were refused, and a normal asset (`ok.js`) measured 1234 bytes.
- **Who:** anyone who controls a crawled page or a host it links to, i.e. an outside attacker. No QC account needed.
- **Impact:** blind or semi-blind SSRF (HEAD/GET to internal or metadata addresses), with the response size leaked. Response bodies are not returned.
- **Existing tests:** none for page weight.

### SEC-02 — Formula injection in the ops ticket workbook (Medium, confirmed)

- **Path:** `GET /api/v2/sites/{id}/internal-tickets/{tid}/attachment.xlsx` (`qc6/api/app.py:825-835`, any member) → `internal_tickets.attachment_rows` (`:359-376`) → `write_attachment` (`:380-428`), which does an openpyxl write-only `ws.append(raw values)`.
- **Root cause:** openpyxl stores any string starting with `=` as a formula (cell type `f`). The values come from:
  - crawled finding evidence (subject, detail, value, example_url) — **outside-attacker controlled**;
  - the ticket title/text template (editor-set).
- **Reproduction** (`sec1_repro/repro_cells.py`):
  - `About!B6` (title), `About!B9` (template text) and `Affected addresses!C2` (crawled detail) were all saved as type `f`.
  - Values starting with `+ - @ \t` were saved as type `s` (safe in XLSX).
- **Who:** an outside attacker (page content) or an editor (template). The victim is whoever opens the attachment.
- **Impact:** formulas run in Excel/LibreOffice: `HYPERLINK` phishing, data exfiltration via `WEBSERVICE`/DDE-style payloads (depends on client settings).
- **Other workbooks:** the xlsxwriter books (`strings_to_formulas: False`) were verified safe.

### SEC-03 — CSV formula injection, wider than reported (Medium, confirmed)

These outputs write raw cells with no formula neutralisation:

| Output | Location | Attacker-influenced field |
|---|---|---|
| Package `data/Pages.csv`, `All_Links.csv`, `All_Images.csv`, `Excluded_URLs.csv`, `seed/Input_URLs.csv` | `qc6/report_package.py:113` `_csv` | crawled titles, anchors, URLs, alt text |
| `data/Non_Domain_URLs.csv` | `qc6/host_audit.py:216-276` | crawled URLs |
| internal-tickets.csv | `qc6/api/app.py:849-853` | ticket title/text |
| lists `rejected.csv` | `qc6/api/app.py:1466` | uploaded values |
| logs `urls.csv` | `qc6/api/app.py:2499` | URLs from server logs (**any internet visitor**) |
| growth `urls.csv` | `qc6/api/app.py:3271` | crawled titles |
| growth `queries.csv` | `qc6/api/app.py:3427` | Search Console queries (**any searcher**) |
| job URL CSV | `qc6/jobs.py:510` `urls_csv` | URLs |
| Data Explorer export | `qc6/data_explorer.py:194-211` | any column |
| html store index | `qc6/html_store.py:28-38` | URLs (low) |

- **Already safe:** compare, feed, `export.py:62`, inventory, extraction, custom-js CSV.
- **Inconsistent helpers in use today:**
  - `workbook._cell` handles `= + - @` and adds a visible apostrophe.
  - `inventory._cell`, `facts.cell` and `export.py` handle `= + - @ \t \r`.
  - The `facts.py` duckdb regex, the engine's `on_page_csv_packager._safe`, and `data_explorer._cell` (no escaping) each behave differently.
- **Reproduction:** `report_package._csv` wrote `=HYPERLINK("http://evil.test","x")` unchanged.
- **Root cause:** there is no single shared cell sanitiser, and each writer chose its own (or none).

### SEC-04 — Integration authorisation (High/Medium, confirmed)

- **Path:** `POST /api/v2/integrations/{iid}/run` (`qc6/api/app.py:3885-3891`) → `run_integration(iid, body.url, **params)`.
- **Root cause:**
  - Only `current_member` is checked: no role check (unlike `can_edit`, `app.py:240`) and no check that `url` belongs to a workspace site.
  - `params` are passed through (e.g. IndexNow `submit=True`).
- **Reproduction** (`sec1_repro/repro_api.py`, MockTransport, nothing leaves the machine):
  - A **viewer** ran IndexNow with `submit=True`. Recorded outbound calls: `GET https://ours.test/server-side-key-123.txt` and `POST https://api.indexnow.org/indexnow`, using the **server's IndexNow key**.
  - A viewer ran `security_headers` against a site that is not in the workspace: 3 outbound requests.
  - Control: the same viewer's `PATCH /sites/{id}` → 403.
- **Catalogue:** ai_access, security_headers, structured_data, pagespeed (key), wayback, indexnow (key, submit), bing_webmaster (key), google_search_console (service account).
- **Who:** any workspace member, including read-only viewers.
- **Impact:**
  - Writes to search engines under the owner's identity.
  - Spends API quota and keys.
  - Lets QC be used as a scanning proxy against arbitrary hosts.
- **Existing tests:** none at the API level. The SPA does not call these endpoints today, so they are reachable via API/curl only.

### SEC-05 — Inspector DNS-rebinding SSRF (Medium, raised from Low; confirmed)

- **Path:** `/extract` (`app.py:2260`) and `/inspect` (`app.py:2795`) → `qc6/inspector.fetch()` (`inspector.py:517`).
- **Root cause:**
  - The fetch uses a manual redirect loop (up to 6 hops) with an `is_safe_url` string check per hop, then connects with a client that has **no pinned transport**.
  - `_resolve_and_check_hostname` is `@lru_cache(maxsize=32768)` with no TTL (`url_normalizer.py:75`).
  - So the check and the connection resolve DNS separately.
- **Reproduction:** with rebinding simulated (first lookup 127.0.0.2, then 127.0.0.3):
  - The check passed and the connection went to the internal host.
  - The response was `status=200 body='SECRET'`, a **full-read SSRF**.
  - `robots.txt` was also fetched from the internal host.
- **Who:** any member who can use Inspector, given an attacker-controlled DNS name.

### SEC-06 — Dev auth by default, exposed by Docker (High, confirmed)

- **Path:** `qc6/auth.py`. `QC6_AUTH` defaults to `dev`; with no header, the caller is the workspace owner. Only `QC6_ENV=production` refuses dev mode (`auth.py:38-39`).
- **Exposure:**
  - `Dockerfile:13` runs uvicorn on `0.0.0.0:8003`.
  - `docker-compose.yml` publishes `8003:8003` (plus a Caddy https profile on 80/443) and sets neither `QC6_AUTH` nor `QC6_ENV`.
  - `.env.example:33` has `QC6_AUTH=dev`.
  - The desktop launcher binds `127.0.0.1` (`launcher.py:104,235`) and is not exposed to the network.
- **Reproduction:**
  - A request with no header → `{"member":{"id":1,…,"role":"owner"}}`.
  - `POST /api/v2/sites` with no header → 201.
- **Impact:** anyone who can reach the port has full owner control (sites, crawls, settings, keys used by integrations).

### SEC-07 — Trailing-dot site identity (Low, confirmed)

- **Path:** `qc6/site_identity.find_site` (`site_identity.py:52-60`).
- **Root cause:** the SQL normalises case and a `www.` prefix but not a trailing dot, while `bare()` in Python strips it. Stored legacy rows like `dotted.example.` therefore do not match `dotted.example`.
- **Reproduction:**
  - With a legacy row `dotted.example.` present, `POST https://dotted.example` → 201 (a new id 4 was created).
  - Control: `https://WWW.Ours.test:8443/x` → 409 (correctly found).
  - `/sites/duplicates` then lists `dotted.example: ['dotted.example.', 'dotted.example']`.
- **Impact:** duplicate site records, split history. No security boundary is crossed.

### SEC-08 — Integration fetcher rebinding gap (Medium, new)

- **Path:** `engine/qcv5/integrations/base.py`. `SafeFetcher` (`:147`) calls `check_safe` (`:115`) per hop and builds a plain `httpx.AsyncClient` (`:156-157`, `trust_env=True`, no pinned transport). `set_transport` (`:40`) exists as a test hook.
- **Root cause:** the same check-then-connect split as SEC-05, combined with the SEC-04 authorisation gap (any viewer, any URL).
- **Evidence:** code trace plus the SEC-05 reproduction of the identical mechanism. No separate network reproduction was run, because the transport path is the same httpx/httpcore code.

### SEC-09 — CSRF in dev mode (Medium, new)

- **Path:** the CSRF guard in `app.py:71-79` is active only when `QC6_AUTH=local` (it requires the `X-QC-Requested-With: qc6` header, which the SPA always sends, `web/src/api.ts:7,25`). In dev mode it is off. There is no CORS configuration.
- **Reproduction** (`sec1_repro/repro_csrf.py`):
  - A cross-site `application/x-www-form-urlencoded` POST to the body-less endpoint `/api/v2/sites/1/feed` → 200, which rotated the feed token.
  - JSON-body endpoints reject a `text/plain` body with 422, so they are effectively protected.
  - 26 body-less POST/DELETE endpoints exist. DELETE needs a CORS preflight, so it is not exploitable this way.
- **Who:** any web page the local user visits while QC runs in dev mode (the default for the launcher).

### SEC-10 — DNS rebinding to the local API (High, new)

- **Path:** no `TrustedHostMiddleware`, no Host check, no Origin check.
- **Reproduction:** `Host: rebind.evil.test` → 200 with the site list.
- **Attack:** an attacker page on `evil.test` rebinds its DNS to 127.0.0.1. The browser then treats the QC API as same-origin with the attacker's page and can **read** responses. In dev mode that gives full owner access through the user's browser.
- **Status:** the server-side precondition is confirmed. A full browser rebinding run was not done (it needs a controllable DNS server; this is well-documented behaviour).

### DEP-1 — Vulnerable dependencies (owner decision)

**Python** (`pip-audit`, 46 packages): one vulnerable package, `pillow==12.3.0` (`requirements.txt:10`).
- 42 advisories (PYSEC-2026-4326…4343, 4363 and related CVE-2026-1123xx / 1128xx / 966xx / 128066-7), all fixed in **13.0.0** (a major version).
- QC's own use (`qc6/domain/visual.py` `changed_ratio`) opens only screenshots QC itself produced (`workers/visit_stage.py:146`).
- reportlab, pdfplumber and python-pptx also load Pillow; pdfplumber parsing an uploaded or crawled PDF image is the most plausible untrusted-input path.

**Frontend** (`npm audit --package-lock-only`, 290 packages): 9 advisories (3 critical, 4 high, 2 moderate).

| Package | Severity | Fixed in | Runtime? |
|---|---|---|---|
| react-router-dom | High | 6.30.6 | **Yes** (open redirect via `//` paths) |
| zod | High | 4.6.7 | **Yes** (memory exhaustion on oversized input) |
| vite, esbuild | Critical / moderate | vite 5.4.21 | Dev server only |
| vitest, tinypool, @vitest/mocker | Critical | vitest 2.1.9 | Test runner only |

The runtime packages are worth patching within the same major. The dev-only issues matter while `vite dev` or vitest's UI is running on a developer machine; the shipped `web/dist` is not affected.

No dependency is changed by this design. Upgrades need owner approval (§14, D7).

---

## 4. Root-cause analysis

| # | Root cause | Findings |
|---|---|---|
| RC-1 | **Two SSRF mechanisms exist, and only one is complete.** `safe_net.PinnedBackend` (connect-time resolve and pin) is correct, but three HTTP clients still use only the string check (`is_safe_url` / `check_safe`). That check also relies on a resolver cache with no TTL, which makes rebinding easier. | SEC-01, SEC-05, SEC-08 |
| RC-2 | **The transport raises an exception callers don't expect.** `BlockedAddress` derives from `SSRFRedirectBlocked`, not `httpx.HTTPError`. Adding only the transport turns one blocked URL into a crash of the whole measurement (reproduced). Only `workers/extras.py:84-85` handles it today. | Fix risk for 1A/1D |
| RC-3 | **No shared spreadsheet-cell sanitiser.** At least six divergent helpers exist, and several writers use none. | SEC-02, SEC-03 |
| RC-4 | **Authorisation is enforced per endpoint by convention** (`can_edit`), with no default for new endpoints. The integrations endpoint was added without it. | SEC-04 |
| RC-5 | **Insecure-by-default deployment config.** Dev auth is the default, and only `QC6_ENV=production` disables it. The container files don't set either variable but bind publicly. | SEC-06 |
| RC-6 | **Browser-origin defences exist only in `local` auth mode**, and no mode validates Host. | SEC-09, SEC-10 |
| RC-7 | **Normalisation is implemented twice**, in Python `bare()` and in SQL in `find_site`, and the two have drifted. | SEC-07 |

---

## 5. Severity and risk assessment

The rating combines exploitability (who, preconditions) with impact. "Default exposure" means as shipped, without the operator configuring anything.

| ID | Attacker | Preconditions | Impact | Default exposure | Rating |
|---|---|---|---|---|---|
| SEC-06 | Network peer | Docker/compose deployment | Full owner takeover | Yes (compose) | **High** |
| SEC-10 | Any website | User runs QC locally in dev mode and visits the page | Read/write owner API via the browser | Yes (launcher) | **High** |
| SEC-04 | Viewer | Has an account | Submissions with the owner's keys; scanning proxy | Yes | **High/Medium** |
| SEC-05 | Member + DNS control | Uses Inspector | Full-read internal SSRF | Yes | Medium |
| SEC-08 | Viewer + DNS control | — | Internal SSRF (read, limited by each integration's parser) | Yes | Medium |
| SEC-01 | Outside attacker | Their page is crawled | Blind SSRF + size leak | Yes | Medium |
| SEC-02/03 | Outside attacker | A user opens an export in a spreadsheet app | Formula execution on the analyst's machine | Yes | Medium |
| SEC-09 | Any website | Dev mode | State changes on 26 endpoints (no read) | Yes (launcher) | Medium |
| SEC-07 | Owner/editor (accidental) | Legacy dotted row | Duplicate records | Rare | Low |

Theoretical or not reproduced: the full browser DNS-rebinding run (SEC-10) and a network-level reproduction of SEC-08. Both are supported by a confirmed server-side precondition and shared code paths.

---

## 6. Proposed technical solutions

### SEC-1A — Page-weight SSRF (SEC-01)

1. Build the client with `transport=safe_transport(settings.allow_private_targets)`, reusing `safe_net`.
2. In `one()`, catch `(httpx.HTTPError, SSRFRedirectBlocked)`, following the precedent in `workers/extras.py:84-85`, and return `{"bytes": None, "why": "address not allowed"}` for that URL only.
3. Keep the first-URL `is_safe_url` check (cheap early refusal, clearer message).
4. **Prototype validated** (`sec1_repro/proto/page_weight.py`): redirects are refused, there are zero internal hits, and `ok.js` still measures 1234 bytes.

### SEC-1B — Spreadsheet/CSV neutralisation (SEC-02, SEC-03)

1. New module `qc6/sheet_safe.py` (pure functions, no dependencies):
   - `csv_cell(v)`: if `str` and the first character (or, per D3, the first non-whitespace character) is in `= + - @ \t \r \n`, prefix `'`. Non-strings are returned unchanged, so numbers stay numbers.
   - `xlsx_text(cell_value)` / a helper that writes strings with `data_type="s"` for openpyxl. XLSX needs **no visible change**: forcing string type is enough.
2. Route every writer listed in §3 SEC-03 through `csv_cell`, and `internal_tickets.write_attachment` through string-typed cells. In write-only mode, use `WriteOnlyCell` with `data_type='s'`.
3. Optionally (D4), make the existing helpers (`workbook._cell`, `inventory._cell`, `facts.cell`, `export.py`) delegate to `sheet_safe`, keeping their current output byte-for-byte. Their tests then pin the behaviour.
4. URLs: a valid `http(s)://…` never starts with a trigger character, so URL columns are unchanged in normal cases.

### SEC-1C — Integration authorisation (SEC-04)

1. Add `kind` metadata to the registry entries (`engine/qcv5/integrations/registry.py`): `read` (public checks), `keyed` (uses a server credential or quota), `submit` (writes to a third party).
2. In `integration_run`:

   | Kind | Who may run it | Target |
   |---|---|---|
   | `read` | any member | must belong to a workspace site (D1) |
   | `keyed` | `can_edit` (editor+) | must belong to a workspace site |
   | `submit` | editor+ or owner-only (D2) | must belong to a workspace site |

   The target check reuses the existing site matching (`site_identity.bare` / the `is_site_url` helpers) against the workspace's sites. Any `params` that change the kind (IndexNow `submit=True`) are evaluated to the stricter kind.
3. `GET /api/v2/integrations` stays open to all members, and gains a compatible `kind` field and per-caller `allowed: bool`.
4. Refusals use the existing problem format: 403 "Viewers can't change this" / 403 "That address isn't one of this workspace's sites".
5. Existing audit logging (`integration.run`) is kept; the outcome is added.

### SEC-1D — Pinned transport for Inspector and integrations (SEC-05, SEC-08)

1. `qc6/inspector.fetch`: add `transport=safe_transport(settings.allow_private_targets)`. Keep the manual redirect loop and per-hop string check (defence in depth, readable errors). Wrap the function so that `SSRFRedirectBlocked` becomes `ValueError("That address isn't allowed (private or local network).")`, keeping the API's existing 400 path. **Prototype validated.**
2. `SafeFetcher.__aenter__`: use `safe_transport(False)` when no test override is set. `set_transport` keeps priority, so existing tests keep working. Map `SSRFRedirectBlocked` into the fetcher's existing error result (`Fetched.error`).
3. **Proxy note:** `trust_env=True` lets proxy env vars route traffic through a proxy, which bypasses pinning (the proxy resolves DNS). The proposal is to set `trust_env=False` for user-supplied targets and keep `trust_env=True` only for `trusted_api=True` calls to fixed vendor APIs (D5). This affects only installations that rely on a forward proxy.
4. The `lru_cache` in `url_normalizer` stays. Once every client pins at connect time it is a performance cache, not a security control. (Adding a TTL is optional and out of scope.)

### SEC-1E — Deployment auth defaults, Host and Origin checks (SEC-06, SEC-09, SEC-10)

1. **Refuse dev auth on a non-loopback bind.** At startup (and in `auth.mode()`), if `QC6_AUTH=dev` and the server is bound to anything other than 127.0.0.1/::1/localhost, refuse to start with a clear message, unless the explicit opt-in `QC6_ALLOW_DEV_ON_NETWORK=1` is set (D6). The launcher (loopback) is unaffected.
2. `Dockerfile` / `docker-compose.yml` / `.env.example`:
   - Default to `QC6_AUTH=local`, with a commented `QC6_ENV=production`.
   - Compose publishes `127.0.0.1:8003:8003` by default (Caddy remains the public entry point in the https profile).
   - Document the first-run owner sign-up.
3. **Host allowlist middleware** (all modes): allow `127.0.0.1`, `localhost`, `[::1]` (any port), plus `QC6_ALLOWED_HOSTS` (comma-separated, e.g. the Caddy domain). Anything else → 400 "Unknown host". This closes SEC-10. Requests with no Host header (some test clients) are allowed.
4. **Origin check for unsafe methods** (POST/PUT/PATCH/DELETE, all modes): if `Origin` (or, failing that, `Referer`) is present and its host is not allowed → 403. Requests without `Origin` (curl, CLI, tests, server-to-server) still work. This closes SEC-09 without forcing the custom header in dev mode.
5. The existing `local`-mode `X-QC-Requested-With` guard stays unchanged.

### SEC-1F — Site identity trailing dot (SEC-07)

1. Change the `find_site` SQL to mirror `bare()`: normalise with `rtrim(lower(btrim(primary_host)), '.')` before stripping `www.`. Compare `$2` (already `bare()`d) and the preference term `$3` on the same expression.
2. No migration; existing rows are untouched; existing duplicates stay listed by `/sites/duplicates` for manual owner action.
3. A DB-level expression unique index (W3-3) remains a separate, later owner decision.

---

## 7. Files and modules expected to change

| Unit | Files changed | New tests |
|---|---|---|
| 1A | `qc6/page_weight.py` | `tests/test_page_weight_ssrf.py` |
| 1B | **new** `qc6/sheet_safe.py`; `qc6/internal_tickets.py`; `qc6/api/app.py` (5 CSV endpoints); `qc6/report_package.py`; `qc6/host_audit.py`; `qc6/jobs.py`; `qc6/data_explorer.py`; `qc6/html_store.py`; optional delegation in `qc6/workbook.py`, `qc6/inventory.py`, `qc6/facts.py`, `qc6/export.py` | `tests/test_sheet_safe.py`, `tests/test_export_formula_injection.py` |
| 1C | `qc6/api/app.py` (`integrations`, `integration_run`); `engine/qcv5/integrations/registry.py` (+ `kind`) | `tests/test_integrations_api_authz.py` |
| 1D | `qc6/inspector.py`; `engine/qcv5/integrations/base.py` | `tests/test_inspector_rebinding.py`, `tests/test_integrations_pinning.py` |
| 1E | `qc6/auth.py` and/or `qc6/api/app.py` (middleware); `Dockerfile`; `docker-compose.yml`; `.env.example`; docs (README/deploy) | `tests/test_host_origin_guard.py`; extend `tests/test_auth.py` |
| 1F | `qc6/site_identity.py` | extend `tests/test_sites_wp3.py` (site identity / duplicates) |

No migration files, no `requirements.txt` / `package.json` change, no `web/` change, so no `web/dist` rebuild is required. The only exception would be if D1 adds UI copy, which is not proposed.

---

## 8. API and permission impact

| Endpoint | Before | After |
|---|---|---|
| `GET /api/v2/integrations` | any member | any member; response gains `kind`, `allowed` (additive) |
| `POST /api/v2/integrations/{iid}/run` | any member, any URL | role by kind; target must be a workspace site (403 otherwise) |
| `/extract`, `/inspect` | 400 for refused URL; may fetch internal via rebinding | 400 (same message family) for rebinding too |
| All endpoints | any Host accepted | Host not in allowlist → 400 |
| Unsafe methods | dev mode: no origin check | foreign `Origin` → 403 (no Origin: unchanged) |
| CSV/XLSX downloads | raw cells | trigger-prefixed CSV cells get `'`; XLSX cells string-typed (same visible text) |
| `POST /api/v2/sites` | dotted duplicate created | 409 with the existing site (same as other duplicates) |

Roles are unchanged (owner/editor/viewer). Viewers keep every read-only page and export. The only things a viewer loses are keyed and submit integrations, and integrations against non-workspace URLs.

---

## 9. Backward compatibility

- **Launcher / local development:** binds 127.0.0.1, and Host `127.0.0.1:<port>`/`localhost:<port>` is allowed. The SPA is same-origin, so its Origin passes. Vite dev server (`localhost:5173` proxying to the API): the proxy rewrites Origin/Host according to its config. 1E must add `localhost:*` origins to the allowlist, and this must be tested (acceptance gate).
- **CLI / MCP automation:** uses the DB directly (`qc6/automation`), unaffected. Scripts using curl send no Origin and an allowed Host, unaffected.
- **Docker users today:** a compose deployment that relied on dev auth over the network will refuse to start until `QC6_AUTH=local` is set (or the explicit opt-in is set). This is a deliberate, documented break of an insecure setup (D6). A release note is required.
- **Reverse proxy / custom domain:** must set `QC6_ALLOWED_HOSTS` (documented; the error message names the variable).
- **Exports:** cells that start with a trigger character now show a leading `'` in CSV (common practice; the existing `export.py` already does this). Numbers and normal URLs are unchanged. The XLSX look is unchanged.
- **Crawler semantics, scoring, QC5 import, QC6 data, PostgreSQL, SQLite WAL, worker registry:** untouched. Page weight returns `bytes: None` only for URLs that redirect into prohibited space (previously they leaked).
- **Windows/macOS/Linux:** pure Python/config changes; no OS-specific code.

---

## 10. Regression test matrix

All network tests use loopback stand-ins (127.0.0.2 policy-patched as "public", 127.0.0.3 as "internal"), a patched `getaddrinfo` for rebinding (handling bytes hostnames), proxy env vars removed, and the resolver cache cleared per test. These patterns are already proven in `sec1_repro/`. No external hosts are contacted.

| Area | Positive (must still work) | Negative (must be refused) |
|---|---|---|
| 1A page weight | public asset measured; public→public redirect followed; HEAD-fallback-to-GET | redirect → private; 3-hop chain; → `169.254.169.254`; → `[::1]`; one blocked URL does not abort the batch; `allow_private_targets=True` permits local |
| 1B sheets | numbers stay numeric; URLs unchanged; existing escaped exports byte-identical; Unicode | `= + - @ \t \r \n` (and leading-space variants per D3) prefixed in every listed CSV; XLSX cells type `s` (`About!B6`, `B9`, `Affected addresses!C2`) |
| 1C integrations | viewer lists catalogue; viewer runs `read` on own site; editor runs `keyed`; owner runs `submit` | viewer `keyed` → 403; viewer IndexNow `submit=True` → 403 and **zero outbound requests** (MockTransport); any role, foreign URL → 403 |
| 1D pinning | Inspector public page + redirects; robots.txt; integration on public host; `set_transport` override still used | rebinding → 400 (Inspector) / error result (integrations); no connection reaches 127.0.0.3 |
| 1E auth/host/origin | launcher Host `127.0.0.1:port`; `localhost`; SPA same-origin POST; curl without Origin; `QC6_ALLOWED_HOSTS` domain; local-mode CSRF guard unchanged | `Host: rebind.evil.test` → 400; cross-site form POST to `/sites/1/feed` → 403 (token unchanged); dev auth + `0.0.0.0` bind → refuses to start; production + dev still refused |
| 1F identity | `WWW.Ours.test:8443` → 409 (unchanged); new distinct host → 201 | `dotted.example` vs stored `dotted.example.` → 409; `www.dotted.example.` → 409; concurrent creates (advisory lock) → one site; existing duplicates unchanged |
| Full suite | 1,821 tests pass with 0 failures/skips; tsc; vitest; vite build matches dist (no web change expected) | — |

Each unit's PR must run the full suite on the exact final tree, with test hangs and timeouts reported as failures.

---

## 11. Execution dependencies

- 1A depends on nothing. It establishes the `SSRFRedirectBlocked` handling pattern reused by 1D.
- 1D should follow 1A (same pattern, shared test fixtures).
- 1C is independent but should merge **before or with** 1D, because the authorisation fix removes most of SEC-08's attack surface.
- 1B is independent (largest change by file count, lowest risk per file).
- 1E is independent of the others, but needs D6 (Docker break), D8 (allowed-hosts variable name) and a manual launcher plus Vite-dev check.
- 1F is independent; it touches only `find_site`.
- **Branch protection** should be enabled before the SEC-1 PRs merge, so that required checks gate them.
- DEP-1 upgrades are separate PRs, after owner approval, not mixed with SEC-1 code.

---

## 12. Rollback strategy

- One PR per unit, each merged with a merge commit. Rollback is `git revert -m 1 <merge>` of that unit only, the same procedure used for PR #89.
- There is no schema or data change in any unit, so a revert needs no data repair.
- 1E has two layers: an opt-out variable (`QC6_ALLOW_DEV_ON_NETWORK=1`) for the startup refusal, and `QC6_ALLOWED_HOSTS` for Host. Operators can unblock themselves without a code revert. The Origin check has no bypass variable, by design; revert the PR if it misbehaves.
- 1B: if a downstream consumer breaks on the `'` prefix, revert 1B (exports return to the old behaviour). No stored data is affected.

---

## 13. Implementation sequence

| Order | Unit | Size | Reason for position |
|---|---|---|---|
| 1 | **SEC-1E** auth defaults + Host/Origin | M | Highest severity (two Highs), exposed by default |
| 2 | **SEC-1C** integration authorisation | S | High; quick; shrinks SEC-08 |
| 3 | **SEC-1A** page-weight SSRF | S | Outside-attacker reachable; sets the exception pattern |
| 4 | **SEC-1D** Inspector + integration pinning | S | Reuses 1A pattern |
| 5 | **SEC-1B** spreadsheet/CSV | M–L | Many files, low risk each |
| 6 | **SEC-1F** site identity | XS | Low severity |

Each unit gets its own branch, commit(s), PR, full regression and CI. The next unit starts only after approval of the previous one.

---

## 14. Owner decisions required

| ID | Decision | Recommendation |
|---|---|---|
| D1 | Restrict `read` integrations to workspace-site URLs (vs any public URL for members)? | Restrict (prevents scanning-proxy use) |
| D2 | `submit` integrations: editor+ or owner-only? | Owner-only |
| D3 | CSV: also neutralise trigger characters after leading whitespace? | Yes (some spreadsheet apps trim) |
| D4 | Refactor existing escape helpers to delegate to `sheet_safe` in 1B (behaviour-preserving), or leave them? | Delegate, in a separate commit |
| D5 | `trust_env=False` for user-supplied targets in `SafeFetcher` (forward-proxy users lose proxying for those checks)? | Yes |
| D6 | Accept that Docker/compose with dev auth on a network bind refuses to start (opt-in `QC6_ALLOW_DEV_ON_NETWORK=1`)? Default compose to `QC6_AUTH=local` and a `127.0.0.1` port publish? | Yes |
| D7 | Dependency upgrades: Pillow 12.3.0 → 13.0.0 (major); react-router-dom → 6.30.6, zod → patched 4.x, vite → 5.4.21, vitest → 2.1.9? Separate PRs. | Approve as separate PRs after SEC-1 |
| D8 | Name of the allowed-hosts variable (`QC6_ALLOWED_HOSTS`) and whether an empty value means loopback only | `QC6_ALLOWED_HOSTS`, empty = loopback only |
| D9 | Enable branch protection on `main` (required checks: test, macos, wheels) before SEC-1 merges | Yes. The session proxy blocks me from doing it; it needs the owner in the GitHub UI. |
| D10 | Order of units (§13) | As proposed |

---

## 15. Acceptance criteria

SEC-1 is complete only when all of the following are true:

1. Every negative test in §10 fails on `62d94a2` and passes on the unit's branch. The "fails before" step proves each test detects the bug.
2. The full suite passes on the exact final tree of each PR (≥ 1,821 tests plus the new ones, 0 failed, 0 skipped, no hang), and CI wheels/test/macos are green.
3. There is no change to crawler semantics, scoring, migrations, schema, dependencies, QC5 import, or `web/dist` (unless explicitly approved).
4. Manual checks pass:
   - the launcher on 127.0.0.1 works end to end (sign in, create site, crawl, export);
   - Vite dev works;
   - Docker compose with `QC6_AUTH=local` works;
   - compose with dev auth on `0.0.0.0` refuses with a clear message.
5. A single SSRF mechanism is used: every outbound client that takes a user- or crawl-supplied URL uses `safe_net.safe_transport` (verified by grep in the PR description).
6. Every CSV/XLSX writer listed in §3 goes through `qc6/sheet_safe.py` or a verified-equivalent existing helper (verified by grep in the PR description).
7. No secrets in logs, responses or commits. Integration refusals do not reveal keys.
8. Each unit is merged only after explicit owner approval.

---

### Appendix — reproduction artefacts (local scratch, not committed)

`sec1_repro/`:
- `repro_ssrf.py` + `ssrf_results.txt` (SEC-01, SEC-05, prototypes in `proto/`);
- `repro_cells.py` + `cells_results.txt` (SEC-02/03);
- `repro_api.py` + `api_results.txt` (SEC-04, SEC-06, SEC-07, SEC-10);
- `repro_csrf.py` + `csrf_results.txt` (SEC-09);
- `pip_audit.json` and `npm_audit.json` (DEP-1).

All of them run against loopback servers, a throwaway PostgreSQL instance and mock transports.
