# Technical debt register (main `62cc034`)

Companion to `POST_REPORTING_PRODUCT_AUDIT.md` and the roadmap. "Interest" is what the debt costs now.

**Evidence labels:**
- **Measured**: run on 24 Dec 2026.
- **Seen in code**: file and line given.
- **Unverified**: not run.

No item is fixed here.

| ID | Area | Debt | Evidence | Interest | Proposed handling | Roadmap | Approval |
|---|---|---|---|---|---|---|---|
| TD-01 | Tests / rules | 50 of 199 rule codes are named in no test (25%) | Measured: regex over `tests/*.py` against `qc6/domain/rules.py`. List below | Rule regressions and false positives undetected; the score depends on them | Positive + negative fixture per code, plus a meta-test | R1-5 | Yes |
| TD-02 | CI | No Windows job; Python 3.12 only; macOS often cancelled (no runner); `tests/test_phase345.py:220` doesn't parse on 3.11 | `.github/workflows/ci.yml:5,18,36,41,46,53`; `python3.11` parse error measured | Declared platforms are unverified; a flaky e2e reddens main | 3.11 job, Windows job, the quote fix | R1-3 | Yes |
| TD-03 | Backend structure | `qc6/api/app.py` is 4,015 lines with 167 routes; SQL sits both in `qc6/repo/*` (17 files) and in feature modules | `wc -l`, route count (Measured) | Merge conflicts and slow review; harder to see each area's contract | Incremental `APIRouter` split with no path or response change; new SQL goes into `repo/` | R3-2 | Yes |
| TD-04 | Engine size | `engine/qcv5/crawler/on_page_audit_engine.py` 4,508 lines; `qc6/workers/coverage.py` 1,463 | `wc -l` | Hard to change crawl behaviour safely | Leave as is. Extract only when an approved change needs it (crawler semantics are frozen) | — | — |
| TD-05 | Lint | 81 pyflakes warnings (60 unused imports, 4 unused locals, 16 star-import notes, 1 f-string without placeholders); no linter in CI | Measured: `pyflakes qc6 engine` | Dead imports hide real ones; nothing stops new ones | Clean up, then add pyflakes to CI | R3-2 | Yes |
| TD-06 | Scheduling | Two schedulers: `scheduler.py` (site `check_schedule`, journeys) and `schedules.py` (`check_schedules`), both ticked by the worker | `qc6/scheduler.py:64-100`, `qc6/schedules.py`, `runner.py:549,556` | Two code paths for one concept; the site path has no UI | Show the site schedule on the Schedules screen; owner decides on conversion. No removal | R2-5 | Yes |
| TD-07 | Defaults | `Asia/Kolkata` hard-coded in 7 places | `grep -rln "Asia/Kolkata" qc6` (Measured) | Wrong local time for users elsewhere | One setting, defaulting to the machine's zone | R2-6 | Yes |
| TD-08 | CSS | `.drawer` / `.drawer-back` defined twice: `app.css:122-123` and `components.css:86-96`, in the same `components` layer (`tailwind.css:12-13`) | Seen in code | Import order decides the winner; legacy rules linger | Remove the unused legacy pair after checking every drawer screen (with R1-1) | R1-1 | Yes |
| TD-09 | Animation overflow | The drawer's entrance transform isn't clipped: up to 24 px of sideways scroll for 0.2–0.67 s | Measured frame by frame (`drawer.js`) | Intermittent macOS CI failure; visual flicker | Clip the layer | R1-1 | Yes |
| TD-10 | Memory | The SEO extraction dict is kept per page for the whole check (#77); `schema` and `products` dicts likewise | `coverage.py:165,177,196-220`; issue #77 (+37 MB at 10K) | RAM grows linearly | #77's compact storage | R1-4 | Yes |
| TD-11 | Run row size | Seed URL list in `runs.options._urls` (47,724 bytes at 10K), rewritten on options updates | Measured: `pg_column_size`; `runner.py:377-378` | Heavier `SELECT * FROM runs`; linear growth | Keep it in the run folder like `sitemap_alternates.json.gz` | R2-7 | Yes |
| TD-12 | Observability | No file logs; no health endpoint; 10 env names undocumented | No `FileHandler` in `qc6/`; routes list; env scan (Measured) | Lost crash traces; no readiness check | Rotating logs + diagnostics; `/api/v2/health`; docs | R2-3, R2-4, R2-9 | Yes |
| TD-13 | Data protection | No backup or restore tooling — **addressed**: `python -m qc6.admin backup` / `verify-backup` / `restore` (admin guide §5) | No `pg_dump` in the repo; README has no backup section | Total data loss on disk failure | `qc6.admin backup` / `restore` | R1-2 | Yes |
| TD-14 | Dependencies | Pillow 12.3.0 (43 advisories), pypdf 6.17.0 (26), react-router-dom 6.28.0, zod 3.24.1, vite / vitest / tinypool / jsdom (dev) | Measured: `pip-audit`, `npm audit` | Low exposure today (usage traced), but it grows with each advisory | One ecosystem per PR | R1-6 | **Yes, each** |
| TD-15 | Report reachability | Page SEO report has no UI; SEO PDFs missing from the Reports screen and the Report Centre; labels differ between menu and screen | `app.py:3722`; `report_centre.py:32-42`; `ui.tsx:270`; `SeoReport.tsx:35` | Finished features hidden | Wire existing endpoints; one label list | R2-1, R2-2 | Yes |
| TD-16 | Config surface | Excel settings env-only (`QC6_XLSX_LINK_MAX_ROWS`, `QC6_XLSX_COMPACT`) | `xlsx_style.py:31`, `xlsx_compact.py:37`; absent from `runtime_config.py` | Admins can't change them without a restart and shell access | Runtime registry, same defaults (compression stays off) | R2-9 | Yes |
| TD-17 | Copy | "10,000 P pages" phrasing; duplicated date formats on Reports; silent `#/account` fallback in dev | Screenshots `1440-today.png`, `390-reports.png` (scratch sweep) | Small trust and polish cost | Copy fixes | R2-10 | Yes |
| TD-18 | Legacy endpoint | `GET /runs/{id}/package.zip` (V5 path, falls back to the report ZIP) | `app.py:3082`; Phase 4 F12 | Two ZIP routes to explain | Keep. Document as legacy | R3-4 | No (docs) |
| TD-19 | Test environment | The 10K benchmark fixture is uniform (all 200, one template, no images), so image, redirect and hreflang analysis is never exercised at volume | Measured: `pages` by status, `summary.images = 0` | Volume regressions in those paths go unseen | A mixed 10K fixture for benchmarks (still ≤ 10K) | R3-3 | Yes |

## TD-01: the 50 rule codes named in no test

```
PAGE_SERVER_ERROR DESCRIPTION_MISSING NOINDEX_IN_SITEMAP CANONICAL_ELSEWHERE PRODUCT_NAME_MISSING
PRODUCT_CURRENCY_MISSING EMI_MISSING EMI_INVALID ENV_URL_OTHER_SUBDOMAIN SLOW_RESPONSE_TO_TAP DESCRIPTION_OUTSIDE_HEAD
LINK_ACCESS_DENIED LINK_BLOCKED_BY_ROBOTS LINK_TO_PRIVATE_ADDRESS LINK_REDIRECT_UNRESOLVED LINK_INSECURE_HTTP
PAGE_CLIENT_ERROR PAGE_UNREACHABLE SITEMAP_URL_BLOCKED_BY_ROBOTS SITEMAP_URL_PRIVATE SITEMAP_URL_REDIRECTS
SITEMAP_URL_NOT_HTML PAGE_TOO_LARGE_TO_AUDIT PAGE_NO_LINKS CANONICAL_OUTSIDE_HEAD PAGE_NOFOLLOW INTERNAL_NOFOLLOW
TITLE_MULTIPLE DESCRIPTION_TOO_LONG DESCRIPTION_MULTIPLE HEADING_LEVEL_SKIPPED OPEN_GRAPH_INCOMPLETE PAGE_EMPTY
JS_SHELL_SUSPECTED URL_DOUBLE_SLASH SITEMAP_URL_PARAMETERS SCHEMA_JSON_INVALID SCHEMA_MISSING HREFLANG_INVALID_CODE
HREFLANG_NO_SELF HREFLANG_CONFLICT SITEMAP_LASTMOD_INVALID SITEMAP_LASTMOD_FUTURE SITEMAP_UNAVAILABLE
SITEMAP_TOO_LARGE SITEMAP_DUPLICATE_URLS URL_UPPERCASE URL_UNDERSCORES REDIRECT_LOOP PAGE_CO2_HIGH
```

"Named in no test" means the code string never appears in `tests/*.py`. A rule may still be exercised indirectly,
for example through V5 code mapping in `test_v5_map.py`. This is a lower bound on direct coverage.

## Debt that was checked and is **not** debt

- **Report writers.** Seven Excel writers share `qc6/xlsx_style.py` since Phase 3.3. Further merging would be an
  architecture change with no measured benefit.
- **Frontend dependencies.** `@tanstack/react-query` (behind `useLoad`, 68 uses), `react-hook-form` (Mail, Account)
  and `zod` (`lib/forms.ts`) are all used. None is dead weight.
- **API ↔ UI contract.** 0 frontend paths without a backend route, and 0 failed calls in the live sweep.
- **Accessibility basics.** At 1440 px on every screen: 0 unnamed controls, 0 unlabelled inputs, 0 duplicate ids,
  0 images without `alt`, one `h1` per screen. A screen-reader pass is still Unverified.
