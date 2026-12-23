# Phase 3.5 — Report Centre

Branch `report/p3-5-report-centre`, stacked on `report/p3-4-excel-compression` (Phase 3.4) and
`report/p3-3-excel-presentation` (Phase 3.3); none of them is merged. Plan: `PHASE_3_REPORTING_AUDIT.md` section 10
("3.5 Report Centre").

## 1. What the plan asked for, and what was built

| Plan (Phase 3.0, section 10) | Built |
|---|---|
| Record every on-request Excel / PDF build in `reports` | Each report asked for in the Report Centre is a row in the **existing** `reports` table: `kind` (free text, no migration), `status` queued → building → ready / failed (→ replaced), `size_bytes`, `detail.seconds`, `detail.by` (who asked), `error`, `downloads`. |
| Build in the worker's report loop | `report_package.process_one` (the loop in `qc6/workers/runner.py report_loop`) claims the oldest queued job of any kind; packages are built as before, every other kind by `qc6/report_centre.build`. One at a time per worker, `FOR UPDATE SKIP LOCKED`, so several workers never build the same job. A job left `building` by a stopped worker goes back in the queue (existing `recover`). |
| Existing download URLs keep working | Unchanged: every on-request endpoint (`export.*`, `report.pdf`, `non-domain.xlsx`, `seo/report.xlsx`, `report.zip`, `package.zip`) still makes its file while you wait. The Report Centre is an extra way, not a replacement. |
| Additive API: `POST /runs/{run}/reports` with optional `{"kind": ...}` | Without a body: the package, exactly as before (`{"building": true}`). With a kind: `202 {"building": true, "id", "kind"}`; asking again while one waits returns the same job. Unknown kind 400; a check that can't give it 409 with why; viewers 403; other workspaces 404. |
| GET lists every kind | `GET /runs/{run}/reports` lists packages and every Report Centre job (newest first); each item gains `kind` and `label` (additive). The site list (`GET /sites/{id}/reports`) still shows packages only. |
| Reports screen: queued / building / ready / failed / retry / history / size / time | New **Report Centre** panel on the Reports screen (design-system `Panel`, `StatusBadge`, existing list layout): one row per report the check can give, its state as a badge with words (Waiting, Building, Ready, Failed, Replaced), size, build time and age, the failure reason, Build / Rebuild / Try again, the kept copy's download while a rebuild waits, and earlier builds. It looks again every 3 s while something is on its way. |

Reports in the Report Centre: Management report, Full audit workbook, Excel one sheet, Non-domain URL audit, SEO
workbook (Excel), Summary for people (PDF). Which ones a check offers follows the same rules as the screen's
existing `can` flags and the download endpoints: Excel files for completed checks with a page list; the summary PDF
for completed whole-site checks (not spot checks); the SEO workbook once the check has ended.

## 2. Safety

- **Same code as the downloads.** Each builder calls what the on-request endpoint calls (`smt_report.report_file`,
  `export.workbook_bytes` / `xlsx_bytes`, `host_audit.write_report`, `seo_report.summary` + `write_xlsx`,
  `report.gather` + `to_pdf`). Tested: the kept file has the same sheets in the same order as the endpoint's.
  Phase 3.3 presentation and the Phase 3.4 compaction setting apply to both alike.
- **Where files go.** `runs/<check>/package/report-<job>-<kind>.<ext>`: beside the report ZIP, a file (not a folder),
  so retention keeps it with the ZIP; the name is made only from numbers and the kind, never from the site or the
  request.
- **No half files.** Written as `*.part`, renamed when complete; on failure the part is removed and the reason
  recorded on the job (`status = failed`, `error`). A rebuild keeps the earlier ready copy downloadable until the new
  one is ready; then the earlier row becomes `replaced` and its file is removed.
- **Downloads.** Existing endpoint `GET /reports/{id}/download`: workspace check (unchanged), the file must be inside
  the check's own folder (unchanged; tested with a row pointing at `/etc/hostname` → 404), `Content-Type` from the
  kind's fixed list (never from the stored row), `X-Content-Type-Options: nosniff`, `Cache-Control: private,
  no-store`, the download counter and audit log as before.
- **Audit log.** `report.build` with `{"kind", "report"}` for Report Centre jobs (packages keep their old empty detail).
- **Unchanged.** No new table, column, index or migration; no new dependency; no change to crawler, scoring, fix
  identity, SSRF checks, sign-in or permissions; no Redis / Celery.

## 3. Results

**10K check** (DB `p31perf`, 10,000 pages; this branch with Phases 3.3 and 3.4 merged, compaction off). Each report
built once through the Report Centre (`report_centre.build` on a claimed job, as the report loop does), in a fresh
process so nothing is cached; against the same report made on request over HTTP by a freshly started server (also
nothing cached):

| Report | Report Centre build | On request (cold) | Size (kept file) |
|---|---|---|---|
| Management report | 10.9 s | 15.3 s | 1,327,857 |
| Full audit workbook | 32.2 s | 31.1 s | 9,808,626 |
| Excel, one sheet | 16.2 s | 16.4 s | 6,175,952 |
| Non-domain URL audit | 5.6 s | 5.5 s | 2,029,402 |
| SEO workbook | 2.2 s | 2.0 s | 864,896 |
| Summary for people (PDF) | 2.5 s | 1.8 s | 119,751 |

The same files (sizes equal to the byte, apart from the build time stamped inside) in about the same time: the
Report Centre does not make a report faster, it makes it **without the person waiting** (up to half a minute at 10K
for the full audit workbook) and keeps it, so every later download is the stored file. Peak memory of the building
process: 168 MB after all six (one at a time). The first on-request management report includes the server's first
imports. Times vary ±10–15% on this shared 4-core machine.

Note on the benchmark copy: a first run of the measuring script used the worker's own claim, which took the oldest
queued job in the copied 10K database, a package job left queued there since an earlier phase, and built it. Those
numbers were discarded; the script now claims only its own jobs and removes its rows and files afterwards. The
copy now has that one package `ready`; nothing measured depends on it.

![Report Centre on the 10K check: two reports Ready with size and build time, three not built yet, the PDF waiting
for the worker](phase-3-5/report-centre-10k.png)

**Tests** (commit `5eb8865`: this branch's code with Phase 3.4 merged; only this document and the screenshot come
after it):

| Suite | Result | Category |
|---|---|---|
| `tests/test_report_centre.py` (new: kinds, refusals, queue reuse, build and keep, rebuild replaces and removes the old file, failure recorded and retry, download headers, workspace isolation) | 8 passed | Tested locally |
| `tests/test_e2e_reports.py` (new Report Centre step in the browser: build, worker, Ready, kept download, Rebuild, axe) | 2 passed | Tested locally |
| Related suites (Report Centre, Reports screen, e2e reports, report cache, PDF reports, report correctness, Excel presentation, compaction, API) | 171 passed | Tested locally |
| **Full backend suite** (Postgres 16, Playwright UI tests included) | **2,068 passed, 0 failed** (25 min 36 s) | Tested locally |
| Vitest (3 new in `report-centre.test.tsx`) | 77 / 77 passed | Tested locally |
| `tsc` and `npm run build` | passed; rebuilt `web/dist` matches the committed one | Tested locally |
| Lint (pyflakes) | no new warnings (`app.py` warnings identical to `main`) | Tested locally |
| CI on the PR | pending | — |

## 4. Not done, and why

- **The "Download report" menu on New check, Health & trends and All pages** still links straight to the on-request
  endpoints (no "Preparing…" feedback) on this branch. Out of scope here; the Phase 4 audit records it (F2) and
  Phase 5 fixes it in its own PR.
- **E-mail when a Report Centre report is ready:** not asked for; the summary e-mail after a check is unchanged.
- **Deleting kept reports by hand:** not added (no new destructive action without a decision). Replaced copies are
  removed automatically.
