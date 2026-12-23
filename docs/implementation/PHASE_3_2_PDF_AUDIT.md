# Phase 3.2.0 — PDF reporting audit (read-only)

Status: **audit only, for review.** No application code was changed. Base: main `3e90291` (merge of PR #103, Phase 3.1).
Measured on the approved 10K check (10,000 pages, 156,827 findings, 10,197 fixes in the check, 10,190 of them SEO
problems), the same database copy and data folder as the Phase 3.1 benchmark. Machine: the Linux CI-like container,
Chromium from Playwright 1.63 (Skia/PDF m158).

## 1. Existing PDF architecture

One mechanism, four documents. Each PDF is an HTML page built in Python and printed by local Chromium through
Playwright. There is no PDF library, template engine, chart library or font file involved.

```
request ──► API route (qc6/api/app.py) ──► data:  report.gather()          (Postgres)      ─┐
                                                  seo_report.summary()     (Postgres + per-run SQLite, JSON cache)
                                                  seo_status.page_status() (Postgres + SQLite)
                                       ──► HTML:  report.render_html() / seo_report_render.render_site_html()
                                                  / render_page_html()  (f-strings, html.escape, inline CSS)
                                       ──► PDF:   report.to_pdf(html)  ─► Playwright driver ─► Chromium ─► page.pdf()
                                       ──► Response(application/pdf, attachment)          (nothing stored)
```

- **Rendering:** `report.to_pdf` starts the Playwright driver and a fresh Chromium for every PDF, with JavaScript off and
  every network request refused (`ctx.route("**/*", abort)`), loads the HTML with `set_content`, prints A4 with
  16/14 mm margins and backgrounds, and closes everything. `_pdf_lock = asyncio.Semaphore(2)`: at most **two** PDFs at
  once per API process. (The Phase 3.0 audit said "one PDF at a time"; that is wrong: the limit is two.)
- **Where it runs:** inside the request, on the API process's event loop (Playwright is async). PDFs do not use the
  worker registry, the report cache (`report_cache`) or the `reports` table: every click renders again, nothing is
  stored. HTML rendering of the SEO reports runs in a thread (`asyncio.to_thread`); the summary renders on the loop.
- **Failure:** any exception from `to_pdf` becomes a 503 problem "The PDF couldn't be made … Chromium isn't available",
  pointing to the `.html` version (the same document). The HTML routes send a strict CSP (`REPORT_CSP`, no scripts, no
  remote anything).
- **Security:** values are HTML-escaped (`e()` → `html.escape(quote=True)`); no script runs; Chromium cannot fetch
  anything, so a URL inside report data cannot make the server request it (no SSRF path). This must stay.
- **Fonts:** CSS asks for `"Segoe UI", system-ui, -apple-system, "Helvetica Neue", Arial` and
  `ui-monospace, Menlo, Consolas`. No font is shipped, so the PDF uses whatever the server has: on this Linux container
  the embedded fonts are **Inter** and **DejaVu Sans Mono**; on Windows Segoe UI and Consolas; on macOS SF and Menlo.
  The same report looks different per OS. The web app already self-hosts **Instrument Sans** and **JetBrains Mono**
  (`web/src/styles/fonts/*.woff2`, OFL, about 100 KB for the Latin sets), but the PDF does not use them.
- **Headers, footers, page numbers:** none. `page.pdf` is called without `display_header_footer`. Each document ends
  with a `<footer>` paragraph after the last section, which is not a running footer.
- **Charts:** one inline SVG (health trend in the summary, drawn only with 2+ checks); in the SEO reports, CSS bars
  (`<div class='bar'>`, `aria-hidden`, the numbers are in the same row). No chart library, no images.
- **Accessibility:** `lang="en"`, a `<title>`, and the SVG has an `aria-label`. The PDF is **not tagged** and has **no
  bookmarks** (Playwright 1.63 supports `tagged=True` and `outline=True`; they are not used).

## 2. Source-file inventory

| File | Lines | PDF role |
|---|---:|---|
| `qc6/report.py` | 322 | Summary report: `gather()` (data), `render_html()` (HTML + CSS), `_trend_svg()`, `_explain_html()`, **`to_pdf()`** (the one PDF printer for all four documents) |
| `qc6/seo_report_render.py` | 339 | SEO executive and technical reports (`render_site_html`), one page's SEO report (`render_page_html`), shared `CSS`, `_bar`; also the SEO workbook (not in scope) |
| `qc6/seo_report.py` | 359 | SEO summary data: `build()` (counts, `top_issues` = first 20, `EXAMPLES` = 3 per problem, `recommendations` = first 5), JSON file cache, `compare()` (SEO rule changes between two checks; not used by any PDF) |
| `qc6/seo_status.py` | — | Per-rule states and advice used by the SEO summary and the page report |
| `qc6/insights.py` | — | `site_insights()` and `headlines()` for the summary (score points with formula, backlog, page types, visits, journeys) |
| `qc6/inventory.py`, `qc6/opportunity.py`, `qc6/indexability.py`, `qc6/fix_counts.py` | — | Comparison with the previous check, "worth doing first" pages, indexability, count records |
| `qc6/api/app.py` | 3573–3713 | Routes: `GET /api/v2/sites/{id}/report.{html,pdf}?run=`, `GET /api/v2/runs/{id}/seo/report.{html,pdf,xlsx}?audience=executive|technical`, `GET /api/v2/runs/{id}/seo/page-report.{html,pdf}?url=` |
| `web/src/views/Reports.tsx` | 175 | Per check: summary preview (HTML, new tab) and **PDF summary** through `MadeOnRequest` ("Preparing… N s", error shown in place) |
| `web/src/views/SeoReport.tsx` | — | Download menu: SEO report (PDF), Technical SEO report (PDF), SEO workbook: plain `<a href download>` links |
| `web/src/ui.tsx` (`DownloadMenu`) | — | Site download menu: PDF summary and SEO report (PDF) as plain `<a href download>` links |
| Dependencies | — | `playwright==1.63.0` (already used for crawling). Docker image `mcr.microsoft.com/playwright/python:v1.49.0-jammy` |

Frontend findings:

- The **summary PDF** on the Reports screen shows progress and errors (`MadeOnRequest`). The **SEO PDFs** and the PDFs
  in `DownloadMenu` are bare `download` links: no progress, and a 503 or 409 problem response is saved by the browser as
  a failed download or a JSON file, with no message in the app.
- The screens label the files correctly ("SEO report (PDF)", "Technical SEO report (PDF)", "PDF summary"); the report
  metadata (check number, dates) comes from the PDF itself, not from the screen.

## 3. Which document is the "executive" PDF

There are **two** executive-style PDFs today, and the Phase 3.2 brief names one:

| Document | URL | What it has |
|---|---|---|
| **Summary ("Site quality report")** | `sites/{id}/report.pdf?run=` | Health score and formula (footer), five area scores, *why* each area lost points (stored explanation), problems by severity, the ten problems that matter most with their fix text, comparison with the previous check, trend (2+ checks), "worth doing first" pages, indexability, page types, visits, journeys |
| **SEO report (executive)** | `runs/{id}/seo/report.pdf` | Score (no formula, no areas), coverage, 12 SEO elements by state, top 20 SEO problems, 5 recommendations |
| **Technical SEO report** | `runs/{id}/seo/report.pdf?audience=technical` | The SEO executive content + 3 example pages per problem, canonical / mobile / hreflang patterns, every SEO rule (≈150 rows) |
| One page's SEO report | `runs/{id}/seo/page-report.pdf?url=` | One page's 12 elements, rules that didn't pass with evidence, related pages |

The brief's executive structure (score + formula + five areas, issue summary, recommendations, history) matches the
**summary** far more than the SEO executive report. Owner decision **Q1** below.

## 4. Executive report structure (summary, `report.py`), as measured

10K check, latest view: **4 pages**, 98 KB; check #1 view: **3 pages**, 95 KB.

1. Header: site name, base URL, check number, finished time (raw `2026-12-22 16:15`, no "UTC"), made time
   (`23 Dec 2026, 11:22 UTC`), score 43 in large type.
2. "In short": headlines (`10197 open fixes have nobody looking after them.` — no thousands separator).
3. "Health over time" (trend, or "appears after the second check") with the five area scores (no weights), next to
   "Open fixes" / "Problems seen in check #N" by severity with a pages column.
4. "What the score is made of": per area, weight, score, points lost and the costliest fixes.
5. "The fixes that matter most": ten rows (severity, title, fix text cut at 220 characters, count basis, pages, owner,
   status).
6. "Since check #N" (when a previous check exists), "Worth doing first" (8 pages), "Indexability", "Page types",
   "Real-browser visits" / "Journeys", footer line with the formula name.

## 5. Technical report structure (SEO, `seo_report_render.py`), as measured

10K check: SEO executive **3 pages**, 87 KB; technical **12 pages**, 124 KB; one page's report **2 pages**, 88 KB.

1. Header: "Technical SEO report", site, URL, check (`#1 (coverage, completed)` — `coverage` is the internal run kind),
   started / finished, made, score.
2. Banners for failed / cancelled / spot / partial checks, no SEO record, checker errors (good: honest about missing
   evidence).
3. Coverage (4 tiles), elements by state (12 rows with bars), top 20 SEO problems (technical: 3 example pages with their
   detail), "What to do first" (first 5 distinct fix texts), patterns (canonical, mobile, hreflang), **every SEO rule**
   (≈150 rows: 5 state counts and the main Not-tested reasons), footer paragraph.

Against the brief's 17 technical sections, the data that exists today:

| Brief section | Data that exists | In the technical PDF today |
|---|---|---|
| Crawl overview, page inventory | coverage, outcomes; `pages` rows | Coverage tiles only |
| Indexability and crawlability | `indexability.summary()` (used by the summary PDF) | No (element "Indexing and robots" only) |
| HTTP status distribution | `pages.http_status`; SEO page rows | No |
| Canonical | SEO summary `canonical`, relation records | Yes (patterns, rules) |
| Metadata, headings, images, structured data, sitemap, robots | SEO element and rule states, problems | As rule rows and top problems |
| Internal / external linking, redirects | Links rules; `REDIRECTED_LINK`, `BROKEN_LINK` problems; non-domain audit data | As rule rows and top problems |
| Performance, security | problems with those dimensions in `fixes` / `findings`; vitals in insights | **No** (not SEO categories, left out) |
| Prioritised issue register | every problem (`summary.issues`, 10,190 rows) | First 20, "10,170 more in the workbook" |

So every proposed section can be filled from stored data; none needs new collection. Performance and security
problems, indexability and HTTP status are stored but not shown in the technical PDF.

## 6. Existing visual issues (seen on the 10K PDFs, rendered at 50–60 dpi)

| # | Issue | Where |
|---|---|---|
| V1 | **No page numbers, no running header or footer.** A printed page can't be placed or attributed. | All four |
| V2 | **A long unbroken string shrinks the whole document and clips columns.** Stress test (a 300-character URL in a problem title and the base URL): Chromium laid the page out wider than A4 and scaled everything down; 12 pages became 6 with smaller text, and the **Pages and Rule columns and the site name ran off the right edge** (clipped). Only `.mono` cells break words; titles, fix texts, `base_url` and site names don't. | SEO reports; summary (`base_url`, titles) |
| V3 | **Table headers are not repeated** across pages (`<tr><th>` without `<thead>`). The ≈150-row rule table runs over 7 pages with no header after the first. | Technical, summary |
| V4 | **Orphaned heading:** "Top SEO problems" and its header row sit alone at the bottom of page 1; the rows start on page 2. | Technical, SEO executive |
| V5 | **Nearly blank last page:** the summary's 4th page holds only the one-line footer. | Summary (latest) |
| V6 | **Rule codes broken mid-word** (`CANONICAL_CHAI` / `N`) by `word-break: break-all` in a narrow column; the Element column wraps "Language and hreflang" over three lines. | Technical rule table |
| V7 | **Repetition instead of information:** 19 of the executive report's 20 "top problems" are "200 pages link to a page that no longer exists" (one fix per broken target; the target is only in the fix text), and 4 of 5 "What to do first" items are the same advice for different URLs. | SEO executive, technical |
| V8 | **Seven pages of zeros:** the rule table lists every rule, most with 0 everywhere except Pass or Not applicable. | Technical |
| V9 | Fonts differ by OS (section 1); mono falls back to DejaVu Sans Mono here. | All |
| V10 | `section { page-break-inside: avoid }` on sections taller than a page (summary) gives no protection and can push a whole section to the next page leaving a gap. | Summary |
| V11 | An empty "Why / Pages" table header is printed when every page is indexable. | Summary |
| V12 | Mixed date styles: `finished 2026-12-22 16:15` next to `made 23 Dec 2026, 11:22 UTC`. | Summary |

## 7. Data correctness risks

| # | Risk | Evidence | Severity |
|---|---|---|---|
| C1 | **Severity "pages" add up per problem, not per page.** "Low: 10,109 problems — 100,201 pages" on a 10,000-page site. The column sums pages over problems (the same page counted once per problem), with no label saying so. A reader takes it as affected pages. | `report.gather` / insights backlog `pages`; visible on page 1 | High (misleading) |
| C2 | **The headline compares scores made with different formulas.** `insights.headlines()` says "Health is up N points over the last K checks" from the first and last points without checking `formula` (only the area change is guarded). Over the 1.0 → 2.0 change it compares 30/20/15/20/10/5 weights with 35/25/20/10/10. | `qc6/insights.py` 278–283; `_score` guards `dimension_change` only | High (historical) |
| C3 | **The trend line joins scores of different formulas** without a mark, and its y-axis starts at `min − 5`, not 0, which makes small changes look large; only the last value is labelled. | `report._trend_svg` | Medium |
| C4 | **SEO reports show a score without its formula or areas.** The score comes from `runs.summary.score`; on the 10K check it equals the snapshot (43.4, `qcv6-health-2.0`), but the PDF doesn't say which formula. | `seo_report.build` `check.score` | Medium |
| C5 | **Problem counts and page counts sit side by side without a definition:** "10,190 SEO problems found" next to "10,000 pages"; the top-problem "Pages" per row can't be summed (pages overlap across problems). | SEO coverage tiles, top problems | Medium |
| C6 | **Per-rule totals don't exist yet.** Grouping the 10,190 SEO problems by rule (10 rules in this check: 10,000 of them are READABILITY_DIFFICULT, one problem per page; 50 are BROKEN_LINK, one per broken target) is what the executive view needs, but pages per rule must be distinct pages; for rules whose findings don't list every page (`fix_counts` "capped"), a distinct count from `findings` would undercount and must say "at least" or use the count records. | `fix_counts` capped rules; `findings` | Medium (for the redesign) |
| C7 | Numbers without separators in headlines (`10197`). | `insights.headlines` | Low |
| C8 | `coverage` (internal run kind) printed in the SEO header. | `_head` | Low |

No case was found where a PDF shows a number that its own data source doesn't hold: C1–C3 are labelling and
comparison problems, not wrong arithmetic. Phase 3.1's run isolation holds for the summary (`run=`) and the SEO reports
(per check).

## 8. Pagination problems

V1–V6 and V10–V11 above. Specifically for large reports:

- The technical PDF is bounded today (top 20 problems × 3 examples; one row per rule), so 10K pages give 12 pages, not
  thousands. The bound is disclosed ("10,170 more in the workbook").
- What breaks first in a larger or messier check is not length but **width** (V2): any long URL or token in a
  non-monospace cell scales the whole document.
- There is no rule keeping a heading with what follows (`break-after: avoid`), no `<thead>`, no `break-inside: avoid`
  on single rows of the summary tables.

## 9. Performance (10K, in-process, best of 3; main's code)

| PDF | Data prep | HTML | Print (driver + Chromium) | Total | Pages | Size | Tables / rows | Charts |
|---|---:|---:|---:|---:|---:|---:|---|---|
| Summary, latest | 0.13 s (first call 0.50 s) | <1 ms | 0.51 s | 0.64 s | 4 | 98 KB | 7 / 38 | 0 (one check only) |
| Summary, check #1 | 0.34 s | <1 ms | 0.50 s | 0.84 s | 3 | 95 KB | 6 / 36 | 0 |
| SEO executive | 0.03 s (cached summary) | <1 ms | 0.52 s | 0.55 s | 3 | 87 KB | 2 / 34 | 12 CSS bars |
| Technical SEO | 0.03 s (cached summary) | 2 ms | 0.56 s | 0.59 s | 12 | 124 KB | 4 / 180 | 12 CSS bars |
| One page's SEO | 0.01 s | <1 ms | 0.49 s | 0.50 s | 2 | 88 KB | 2 / 31 | 0 |

- **SEO summary, cold** (first request after a check or after its fix rows change): queries 0.55 s + build 3.0 s;
  cached read 0.04 s.
- **Where the print time goes** (technical report, 3 runs): Playwright driver start **0.33–0.37 s**, Chromium launch
  0.05 s, `set_content` 0.10 s, `page.pdf` 0.05–0.06 s, close 0.04 s. More than half of every PDF is starting the
  Node driver; the actual rendering is about 0.15 s.
- No repeated queries or aggregations were found inside one PDF; the summary's `gather` makes one pass of about a dozen
  queries; the SEO PDFs read the cached summary.
- Earlier HTTP measurements (Phase 3.0 / 3.1, fresh server, cold) were 1.3–1.5 s for the summary and 0.6–0.8 s for
  the SEO PDFs; the difference is server start-up work and the first `gather` call.

## 10. Memory

- **Python process:** about 100 MB peak RSS during any of the PDFs (the data is small; the SEO summary without detail
  is a few hundred KB).
- **Chromium + Playwright driver:** **495–550 MB** peak RSS, summed over the child processes (sampled every 50 ms). RSS
  counts shared libraries once per process, so real use is lower, but this is the number an operator sees.
  The Phase 3.0 figure (+26–28 MB) measured the API process only and missed this.
- With `_pdf_lock` at 2, two PDFs at once can take **about 1 GB** of child processes for a moment. A reused browser
  would keep a few hundred MB resident between PDFs instead.
- No large images or intermediate files: the HTML is 10–51 KB and lives in memory; the PDF bytes are returned whole
  (≤124 KB).

## 11. Testing gaps

What exists:

- `tests/test_api.py`: `report.pdf` → 200, starts with `%PDF-`, larger than 5,000 bytes; another workspace's site → 404.
- `tests/test_seo_report.py`: SEO executive / technical / page PDFs → 200, `%PDF-`, file name; HTML and summary content
  through the API.
- `tests/test_report_score.py`, `tests/test_fix_counts.py`: summary **HTML** content (formula label, historical
  check shows that check, count labels, missing count records → 409/labels).
- `tests/test_e2e_seo_report.py`: the SEO screen's download links (browser).
- `tests/test_report_correctness.py` (Phase 3.1): the summary's HTML in the run-isolation and reconciliation checks.

Gaps (Phase 3.0 named the first one; it **still exists**):

- **No test calls `to_pdf` directly or reads a PDF:** no page count, no text extraction, no header/footer or page-number
  check, no check that the PDF and the HTML say the same thing.
- No pagination tests: long URLs (V2), long titles, many rows, repeated table headers, orphaned headings.
- No empty-data PDF tests (a check with no problems, no score, no SEO record) and no large-report PDF test.
- No test of the history headline across formulas (C2) or of the severity pages label (C1).
- The management report generator: Phase 3.0's "no test imports `smt_report`" is **closed** by Phase 3.1
  (`test_report_correctness` builds it and reconciles its Dashboard).
- Tooling: `pypdf`, `pdfminer.six`, `pdfplumber`, `pdftotext` and `pdfinfo` exist in this container but **none is in
  `requirements.txt`**; CI installs only `requirements.txt`, so a PDF text test needs either a new test-only dependency or
  checks that don't extract text. Owner decision **Q2**.

## 12. Proposed improvements

All within the existing design (HTML + local Chromium through Playwright, same routes, same data, same security
settings). No new service, engine, database or infrastructure.

**A. Shared PDF foundation (3.2.3 / 3.2.4), used by all four documents**

1. One print stylesheet module (`qc6/pdf_style.py` or inside `report.py`): type scale, spacing, colours from the app's
   tokens, severity colours (existing), number and date formats (one `dd Mon yyyy, HH:MM UTC` everywhere).
2. Self-hosted **Instrument Sans** and **JetBrains Mono** (the app's own OFL fonts, ≈100 KB) embedded in the HTML as
   `data:` fonts, so a PDF looks the same on Windows, macOS and Linux. Needs the woff2 files copied into `qc6/assets`
   (package data). No network fetch, no new dependency.
3. Running header and footer with Chromium's `display_header_footer` templates: site, report type, check number,
   generated date, **"Page N of M"**. No confidentiality wording (the product has no such policy).
4. Pagination rules: `<thead>` on every table (Chromium repeats it on each page), `break-inside: avoid` on rows and
   small blocks, `break-after: avoid` on headings, no `page-break-inside: avoid` on whole long sections,
   `overflow-wrap: anywhere` on all text cells and headers (fixes V2), `table-layout: fixed` with set column widths for
   the wide tables, footer text moved into the running footer (fixes V5).
5. `tagged=True` and `outline=True` in `page.pdf` (accessible structure and bookmarks from the headings), both
   supported by the pinned Playwright 1.63.

**B. Executive PDF (3.2.1)** — on the summary (`report.pdf`) if Q1 = summary

- Cover block: site, URL, check, started / finished, generated, formula version.
- Executive summary: score with formula; five areas with their **weights** (35/25/20/10/10, read from the stored
  snapshot, never recomputed); headlines; critical and high counts.
- Issue summary by severity with **problems** and **distinct affected pages** as separate, labelled columns (fixes C1:
  distinct pages from the check's findings, using the count records where the findings are capped).
- Recommendations: the problems' own fix texts, grouped by rule, with pages affected and an example — nothing invented.
- History: previous score, current score, difference and problem changes **only when the formulas match**; otherwise
  both scores with "made with different formulas; not compared" (fixes C2, C3: also mark formula changes on the trend
  and start its axis at 0 or label the range).

**C. Technical PDF (3.2.2)** — on the SEO technical report

- Sections only where data exists: crawl overview and outcomes; indexability and crawlability; HTTP status
  distribution; the 12 elements; canonical / mobile / hreflang; links and redirects; performance and security problems
  (from the check's fixes); prioritised issue register.
- **Issue register grouped by rule**: rule code, title, severity, problems, distinct pages, up to N example URLs with
  evidence and the fix text. 10,190 SEO problems become 10 rule groups at 10K (17 rules over all 10,197 problems of the check, with the security and HTTPS ones), each with accurate totals. Disclose the
  example limit and point to the SEO workbook / CSV for every row (no silent truncation).
- Rule table: rules with anything other than Pass / Not applicable in full; the all-pass rules as one compact list,
  so the 7 pages of zeros shrink without hiding a rule.
- The SEO executive report gets the same foundation and the grouped top problems (fixes V7).

**D. Frontend** (small, optional; could move to the Report Centre, 3.5): SEO and menu PDF downloads through the existing `MadeOnRequest` pattern, so progress and
errors show in the app. Same URLs, no API change.

**E. Performance (3.2.5)** — measure first, then decide

- Rendering is ≈0.15 s; the driver start is ≈0.35 s. Option: one Playwright driver + browser per API process, started
  on first use, restarted on error, closed at shutdown; saves ≈0.35–0.4 s per PDF but keeps several hundred MB resident.
  Recommend **measuring after A–C** and deciding then; not needed for correctness.
- Keep PDFs in the request (each is < 1 s at 10K). The worker registry is not needed unless the redesigned technical
  report exceeds a few seconds at 10K.
- Keep `_pdf_lock` at 2 and record the child-process memory in the benchmark.

**F. Tests (3.2.6)**

- Direct `to_pdf` tests: signature, opens, page-count range, text contains site, check, score, formula, section titles,
  "Page 1 of N" in each page's footer, header on every page.
- PDF ↔ data tests: score, formula, severity problem counts, distinct pages per severity and per rule, history only
  when formulas match.
- Pagination: a 300-character URL in a title and base URL keeps the page width (no shrink: a text line at body size
  on page 1), many rows repeat the header, no orphaned heading on a page's last line, no blank last page.
- Empty data: no problems, no score (spot check), no SEO record, failed / cancelled check.
- 10K test in the benchmark only (not in CI).
- Regression: the six workbooks and CSVs compared cell by cell with main (as in Phase 3.1), scoring tests unchanged.

## 13. PR boundaries

One PR, `report/p3-2-pdf`, as the brief asks, with one commit per step so each can be reviewed alone:

1. This audit (docs only) — current commit.
2. Shared foundation (A): stylesheet, fonts, running header/footer with page numbers, pagination rules, tagged PDF.
3. Executive PDF (B) with the C1–C3 fixes.
4. Technical PDF (C) and the SEO executive's grouped problems.
5. Frontend downloads (D).
6. Tests (F), written alongside each step and completed here.
7. Benchmark (10K before/after, data prep vs render, Chromium memory) and before/after page samples in the PR.

Out of scope (numbering as in the owner's Phase 3.3–3.5 briefs): workbook presentation (3.3), Excel compression (3.4), Report Centre (3.5), any change to scores,
weights, severities, rules, crawl, fix identity, report data contracts (`seo/summary` JSON stays as it is), routes or
API responses.

## 14. Owner decisions needed

| # | Decision | Recommendation |
|---|---|---|
| Q1 | Which document is the **Executive PDF**? | The **summary** (`report.pdf`): it already has the score, formula, areas, history and recommendations the brief asks for. The SEO executive report keeps its URL and gets the shared foundation and grouped problems. |
| Q2 | PDF text checks in CI need a reader. | Add **`pypdf`** (pure Python, BSD, no compiled parts) to `requirements.txt` as a test-only line, pinned to the version already in this container. Alternative: no new package and only structural checks (signature, page count by object scan), with no text assertions. |
| Q3 | Embed the app's own OFL fonts in the PDFs (≈100 KB per PDF, copied into `qc6/assets`). | Yes. |
| Q4 | Fix C1 (severity pages) and C2 (history headline across formulas) in the **shared** `insights` code, which also feeds the Overview screen and the e-mail. | Yes, in this PR, since the PDF shows them; the label changes, not the numbers. Otherwise PDF-only fixes and a backlog item. |
| Q5 | Reused browser per process (E). | Decide after measuring the redesigned PDFs. |
