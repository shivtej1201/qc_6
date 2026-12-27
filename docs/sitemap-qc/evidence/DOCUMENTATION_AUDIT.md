# Sitemap QC documentation audit

Package version 1.0, 26 December 2026. Code state: commit `4210acb`.

| # | Audit point | Method | Result |
|---:|---|---|---|
| 1 | Statements match the code | Each limit, timeout, mapping, rule, severity, endpoint, setting and fix transition was read from the source before it was written: `sitemap_extractor.py`, `sitemap_audit.py`, `runner.discover_urls`, `rules.py`, `fixes.after_run`, `score_scope.py`, `api/app.py`, `Fixes.tsx`, `main.tsx`. One behaviour was confirmed by running it: **Check this fix now** on a sitemap fix (check #6, fix stayed open). | Pass |
| 2 | Findings match the app | Counts and ids in the report were compared with `evidence/sitemap_fixes.json` and `sitemap_fix_events.json`: 13 sitemap fixes on the Faulty site (7 / 2 / 2 / 2), 13 `found` events in check #1, 13 `verified` in check #5; fixes 51 and 57 on the No-sitemap site. | Pass |
| 3 | Scoring | Points were compared with `evidence/score_snapshots.json`: 2.12 per high sitemap fix at 33 pages, 17.5 at 4 pages, SITEMAP_FORMAT_INVALID absent from the breakdown. The formula and weights come from `qc6/domain/score.py`. Nothing was changed. | Pass |
| 4 | Timing and TAT | Every measured value comes from the app log, the database, the fixture log or `stage-timing-matrix.jsonl`. Estimates are labelled *estimate*, with their assumptions stated, and are never called guarantees. | Pass |
| 5 | Screenshots | All 18 were taken from the running app with Playwright and viewed one by one. One wrong capture (History through a wrong route: "This site isn't here any more") was retaken through the app's own route. | Pass |
| 6 | PDF layout | All 75 pages were rendered to images. An automated scan found no ink in the side margins. Contact sheets were reviewed visually, and table pages at readable size. Pandoc's equal column widths were removed so that words are not split. Each PDF has a cover, contents, page numbers, version and date in the footer, and fonts embedded (DejaVu). | Pass |
| 7 | Excel | `qc6.xlsx_check` reports 0 problems in all 6 workbooks. The row counts of `SITEMAP_QC_RESULTS.xlsx` equal the evidence: Findings 16, Fix events 30, Checks 6, Benchmark matrix 24, Sitemap inventory 42, Fixture requests 44, Scenarios 24. Not opened in Microsoft Excel. | Pass (structure only) |
| 8 | Links | Script check of the relative links in the Markdown: 52 links, 0 broken. One match was a regular expression in a code span, not a link. Local links in the PDFs are rendered as plain text. | Pass |
| 9 | Versions | Every document states product 6.0.0 and the date 26 December 2026. Documents that describe tested code state commit `4210acb`. | Pass |
| 10 | Prohibited-reference scan | A case-insensitive scan of every file in this folder, including text extracted from the PDFs and the workbook XML: 0 hits. A scan for machine paths: 0 hits. | Pass |
| 11 | No unverified feature described as complete | The classification uses the brief's categories. Not implemented: retries, future and missing lastmod in V6. Partially implemented: the per-file inventory in the app. Implemented but not independently validated: the PDF summary for sitemap content. Blocked: live sites. | Pass |
| 12 | User guide matches the UI | Every label quoted in the guide was found in the web app's source (17 labels) and is visible in the screenshots. | Pass |
