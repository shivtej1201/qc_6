# Report optimisation plan

Reuses `qc6/report.py` (executive HTML → PDF in local Chromium), `qc6/report_package.py` (per-check ZIP, `reports`
table, background queue), `qc6/workbook.py`, `qc6/export.py`, `qc6/smt_report.py`. No second report engine.

## What's wrong today (measured / read, see FEATURE_GAP_MATRIX.md)

1. The executive report is built per site from live tables on each request and never stored: not reproducible, not
   immutable, changes when a fix is edited.
2. Its footer names `qcv6-health-1.0`; the score is `qcv6-health-2.0`.
3. It has no crawl summary (crawled, unique, duplicates, indexable / non-indexable, status code totals), no category
   scores with change, and lists only the top 10 fixes.
4. No technical PDF.
5. ~70 V5 checks reach reports as "Page check" rows with a generic sentence (fixed in roadmap Phase 2).
6. Template-projected counts are shown as if measured.
7. No automated test that report numbers equal the crawl data.
8. Excel builds are the slowest report step (5,000 pages: workbook 11.6 s, one-sheet 7.8 s, management 4.6 s).

## Phase 4 — report data and accuracy

1. **One report data set per check** (`report_data(run_id)`), computed from the check's own tables: crawl summary,
   status code totals, indexability, category scores from that check's `score_snapshots`, fixes as they were at that
   check (`findings` of the run joined to the fix's rule / severity), comparison with the previous complete check.
   Executive, technical, Excel and CSV all read it, so they can't disagree.
2. **Finalised and stored**: when a check's report package is built, the executive and technical PDFs (and their
   `report_data.json`) are written into the same report folder and recorded in `reports` (`kind` = `executive`,
   `technical`). The site-level `/report.{fmt}` keeps working and serves the latest stored one; a rebuild creates a
   new row and marks the old one `replaced`, never overwrites.
3. **Reconciliation test** on fixture crawls: every number in `report_data` equals an independent query on the SQLite
   crawl file and Postgres (pages crawled, unique URLs, status totals, indexable counts, issue counts, affected URL
   counts, category scores recomputed from `score.compute`).
4. Fix the formula label (read it from the snapshot).

## Phase 5 — formats

1. **Executive PDF**: site details, crawl summary, score and category scores with change, findings by priority
   (critical / high / medium / low counts and top items), key recommendations, comparison.
2. **Technical PDF**: per rule — what's wrong, why it matters, affected URL count (measured / projected), up to N
   example URLs with evidence, how to fix, priority, effort; sections for response codes, redirects, indexability,
   metadata, canonicals, headings, links, images, structured data, hreflang.
3. **Excel / CSV**: stream rows (constant memory); one shared "Issues" sheet with the same columns as the technical
   PDF. Benchmark at 20K / 100K pages before and after.
4. PDF of a large site stays bounded: example URLs capped per rule, full lists in the CSV / XLSX (linked from the PDF).

## Phase 6 — history

Comparison adds persistent issues, per-rule count change, category score change, indexability change and inventory
change, taken only between complete checks (a failed or partial check is shown but never used as the "before" for
resolved counts).

## Phase 7 — UX

Reuse existing screens: a **Reports** panel on the check (preview executive / technical, download PDF / XLSX / CSV /
ZIP, history of builds), category filter on Problems, category breakdown on Insights. No new navigation group.

## Phase 8 — scale and production

Benchmarks with `scripts/bench_site.py` at 10K, 100K and 300K pages (500K if disk allows in CI-like hardware):
crawl rate, duration, peak RSS, CPU, Postgres query latency, queue latency, report / PDF / Excel times. Results go in
`IMPLEMENTATION_STATUS.md`; no target is promised before it is measured.
