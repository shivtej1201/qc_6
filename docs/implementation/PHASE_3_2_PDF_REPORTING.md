# Phase 3.2: Professional PDF reporting (implementation)

The audit and plan are in `PHASE_3_2_PDF_AUDIT.md`. The owner approved them with the recommended answers to Q1–Q5.
This file records what was built, how it was tested, the 10K benchmark and what is still open.

Baseline: main `3e9029198cd3f58aef34393a8f62edb30af05511` (merge of PR #103). Branch: `report/p3-2-pdf`.

## 1. Scope

| Area | Done | Not done (and why) |
|---|---|---|
| Shared PDF foundation (fonts, tokens, formats, running header and footer, pagination CSS) | `qc6/pdf_style.py`, used by all four PDFs | — |
| Executive report (Q1: the summary, `sites/{id}/report.pdf`) | Rebuilt on the foundation, with corrected numbers (C1) and history (C2/C3) | — |
| SEO executive report | Foundation, check header with formula, area scores, every SEO rule grouped (V7) | — |
| Technical SEO report | Foundation, crawl overview, HTTP status, indexability, prioritised issue register with evidence, other (non-SEO) problems, patterns, every rule | See §8 |
| Page SEO report | Foundation and running header and footer | No content change |
| Frontend "made on request" for SEO PDFs (audit proposal D, optional) | Not done | Not needed for the PDFs; it belongs with the Report Centre (Phase 3.5) |
| Reused browser (Q5) | Not done | Measured after the redesign (§6): printing is 0.55–0.65 s of 0.56–1.1 s and unchanged, so not worth the added risk now |

No API, data contract, scoring formula, weights, severity, priority, crawler or rule semantics changed. The summary JSON
(`/seo/summary`) and its cache are unchanged. No migration. No new runtime dependency: `pypdf==6.17.0` is added to
`requirements.txt` for tests only (Q2).

## 2. Shared foundation: `qc6/pdf_style.py`

- **Fonts (Q3).** The app's own OFL fonts are embedded as base64 `@font-face` rules, so the PDF looks the same on every
  OS (V9). Font files are in `qc6/assets/fonts/` (package data `assets/fonts/*`), with their OFL licences and a README.
  - JetBrains Mono 400 is a straight copy of `web/src/styles/fonts`.
  - Instrument Sans 400 and 600 are static instances of the app's variable font, made with fontTools `varLib.instancer`.
    Chromium writes a variable font into a PDF as Type 3 glyphs; static instances embed as ordinary subset TrueType.
  - `font-synthesis: none` stops Chromium drawing a bold it doesn't have (that would also be Type 3).
  - The running header and footer carry the regular Latin face inline, because Chromium's templates don't see the
    page's styles.
- **Tokens and formats.** One palette and severity colours; `n()` writes 1,234 / 12.5 / — (C7); `when()` writes
  `16 Dec 2026, 09:05 UTC` everywhere (V12); `kind_word()` turns `coverage` into "whole-site check" (C8).
- **Running header and footer.** `page_templates()`, passed to `report.to_pdf(doc, page)`, prints on every page:
  - header: site · report · check #, and the time the report was made;
  - footer: the site URL · CrawlPulse QC, and **Page N of M** (V1).

  No confidentiality wording, because the product has no such policy.
- **Pagination CSS.**
  - Table headers repeat on every page (V3).
  - Rows don't split.
  - Headings stay with what follows (V4).
  - Small sections are kept together (`.keep`).
  - Text wraps with `overflow-wrap: break-word`; URLs and mono text wrap anywhere; rule codes wrap only after an
    underscore (V6).
  - Table headers never break inside a word.
  - Together these stop one long string from shrinking the whole document (V2).
- **`to_pdf`.** The signature is backward compatible. It adds `tagged=True` (PDF structure for screen readers),
  `outline=True` (bookmarks from headings), the margins, and the header and footer when given. Scripts stay off and
  every request is still refused.

## 3. Executive report (`qc6/report.py`)

1. **Cover block:**
   - site and website;
   - check number and kind;
   - started and finished time;
   - when the report was made;
   - the score formula, and what the report shows (latest check, or "as it was at that check");
   - the score with its formula underneath.
2. **In short:** the existing headlines. In `qc6/insights.py` they now:
   - never compare scores of different formulas (C2);
   - carry thousands separators (C7);
   - say "counted on N pages for the score" instead of "touching N pages", because that number is summed per fix (C1).
3. **Health score by area:** the five areas with the weights **stored with that check's score** (from `explain`). The
   current weights are used only when the stored formula is the current one. Each area gets a bar.
4. **Open fixes / Problems seen in check #N (C1, C5):** three differently labelled numbers per severity:
   - **Problems:** how many fixes have that severity.
   - **Distinct URLs:** each URL counted once, from the check's own findings. When a problem lists only examples of
     its pages, the number reads "at least" (C6).
   - **Pages counted for the score:** the existing number, unchanged, labelled as summed per problem.

   One line says "N of M pages of check #X have at least one open problem". URLs the check knows of but didn't crawl
   are counted separately. On the 10K check:
   - 10,000 of 10,000 crawled pages have an open problem;
   - 201 `NOT_IN_SITEMAP` URLs (the home page and the `/c/` hubs) aren't crawled pages. Before this split, the report
     would have said 10,201 of 10,000.
5. **What the score is made of:** unchanged.
6. **Recommendations:** the check's problems grouped by rule, most severe and widest first, top 8. Each shows the
   problem's own advice, the number of problems and URLs, the rule code and one example page. The report adds no
   advice of its own. When there are more kinds of problem, it says how many and points to the Excel reports.
7. **The fixes that matter most:** unchanged columns and texts (existing tests pin them).
8. **History (C2):**
   - The previous score is compared only when both scores have the same formula.
   - Otherwise both are shown with their formulas, with the sentence "they were made with different formulas, so they
     are not compared".
   - It also shows problems seen in each check, plus the existing "since check #N" facts.
9. **Health over time (C3):**
   - fixed 0–100 axis, every value labelled;
   - the line breaks where the formula changes, with a "formula changed" marker;
   - the same numbers as a table.
10. Worth doing first, indexability, page types and visits: as before, but the indexability block is skipped when the
    check recorded none (V11).
11. **Closing line:** where the numbers come from, the formula, and that every problem and page is in the Excel
    reports.

New data comes from `check_problems()` (one fix query plus one de-duplicating scan of the check's findings) and
`_history()`. Both read only the anchor check (and, for history, the previous check). Historical reports read every
fix seen in that check; the latest report reads only open-like fixes.

## 4. SEO reports (`qc6/seo_report.py`, `qc6/seo_report_render.py`, routes in `qc6/api/app.py`)

**Routes.** The HTML and PDF routes now read the detail summary, which is cached with the check like the lean one,
plus `report_extra()`:
- the check's own score snapshot (formula, areas, weights);
- distinct URLs per SEO rule;
- for the technical report only: indexability, up to 3 examples per rule, and the check's non-SEO problems grouped by
  rule.

The xlsx route is untouched.

**Header (C4).** The same cover as the executive report, plus the score formula, and the area table with stored
weights.

**Executive SEO report:**
- coverage, areas, SEO elements;
- **Top SEO problems**: one row per rule with a problem (V7: 19 of 20 rows were one rule). Each row shows severity,
  title, "and N more of this kind", the advice, problems, URLs and the rule code. **All** 10,190 problems are grouped;
  none is cut;
- What to do first: one per rule, the problems' own texts.

**Technical SEO report, in order:**
1. Crawl overview.
2. HTTP status of the pages.
3. Areas.
4. Indexability and crawlability.
5. SEO elements.
6. **Prioritised issue register**: every rule, each with why it matters, the fix and up to 3 examples with evidence.
7. What to do first.
8. **Other problems in this check**: security, HTTPS, environment URLs and others, by rule.
9. Canonical, mobile and language patterns.
10. **Every SEO rule**: rules with Fail, Warning or Not tested pages in full, plus all passing or not-applicable rules
    as a compact list per element (V8: 7 pages of zero rows before).

The technical report went from 12 pages to 7 on the 10K check.

**Disclosure.** Each table says what its numbers count, how many problems are grouped, and that every problem and page
is in the SEO workbook.

## 5. Tests

**New: `tests/test_pdf_reports.py` (8 tests).** The PDFs are read back with pypdf. The tests cover:
- the PDF signature;
- "Page N of M" on every page;
- the running header on every page;
- the report's sections, score and formula;
- fonts embedded with no Type 3 (report text only uses covered glyphs);
- a 440-character unbroken string: the page is no wider than A4's printable width and the PDF isn't scaled;
- table headers repeated on every page of a 90-row table;
- history and trend across formulas, both not compared and compared;
- an empty check: no empty sections and one page;
- the C1 labels and distinct-page numbers on real data;
- the font helpers and packaged font files;
- all four PDFs through their HTTP routes;
- CSP `font-src data:` on the HTML routes.

**Changed: `tests/test_insights.py`.**
- One expected sentence changed: "touching 1,340 pages" became "counted on 1,340 pages for the score". The number is
  the same; only the label changes (C1, Q4).
- Two tests were added: formulas not compared, and thousands separators.

All other assertions are unchanged.

**Regression on the 10K check.** The Phase 3.1 harness (`p31baseline.py` and `p31compare2.py`) compared this branch
against main's run of the same tree:
- six workbooks: **0 unexpected cell differences**. The only differences are the 3 build timestamps;
- one-sheet CSV (167,055 rows) and CSV zip: identical apart from the "Report made" line;
- the scoring golden test (`test_compute_is_unchanged`) passes.

The full suite result on the final tree is in the PR description.

## 6. 10K benchmark (before = main `3e90291`, after = this branch)

The data is the 10K check (`p31perf`, check #1: 10,000 pages, 10,197 problems). Measurements are in-process, best of 3,
taken on the same machine one after the other. Generation time is data preparation plus printing.

| PDF | Data prep (s) | Print (s) | Total (s) | Pages | Size (KB) | Python peak (MB) | Chromium + driver RSS (MB) |
|---|---|---|---|---|---|---|---|
| Summary (latest) | 0.13 → 0.49 | 0.51 → 0.60 | 0.64 → 1.09 | 4 → 4 | 98 → 129 | 97 → 100 | 515 → 560 |
| Summary (check #1) | 0.38 → 0.79 | 0.53 → 0.62 | 0.91 → 1.41 | 3 → 4 | 95 → 117 | 102 → 103 | 515 → 568 |
| SEO executive | 0.03 → 0.20 | 0.54 → 0.60 | 0.56 → 0.81 | 3 → 3 | 87 → 112 | 101 → 137 | 512 → 572 |
| SEO technical | 0.03 → 0.43 | 0.57 → 0.64 | 0.60 → 1.08 | 12 → 7 | 124 → 241 | 101 → 138 | 548 → 566 |
| Page SEO | 0.01 → 0.01 | 0.52 → 0.55 | 0.54 → 0.56 | 2 → 2 | 88 → 73 | 103 → 111 | 535 → 569 |

Over HTTP, with a fresh server per export (the Phase 3.0 harness), main → branch:

| PDF | Time | Size |
|---|---|---|
| summary | 1.44 → 2.04 s | 98 → 120 KB |
| SEO executive | 0.72 → 1.41 s | 89 → 115 KB |
| SEO technical | 0.78 → 1.41 s | 127 → 247 KB |

The HTTP SEO executive figure was measured before the executive report stopped loading technical-only data. The
in-process figure above was measured after.

**Where the time goes:**
- `check_problems()` costs 0.3–0.5 s at 10K. It runs one de-duplicating scan of the check's 156,827 findings for the
  distinct-URL counts. The first version used `count(DISTINCT)` over `GROUPING SETS` plus a second query; replacing
  them cut 0.57 s to 0.31 s.
- The SEO detail summary is cached with the check. `report_extra()` costs 0.15–0.35 s.
- Printing grows by about 0.05–0.1 s for the embedded fonts.
- The SEO reports' Python peak grows by about 35 MB, because the detail summary holds the 10,000 page rows.

**Sizes.** PDFs grow by about 25–115 KB, mostly from the embedded font subsets and more content per page. The
technical report is larger in bytes but has 5 fewer pages.

All PDFs stay under 1.5 s in-process and about 2 s over HTTP at 10K. The `asyncio.Semaphore(2)` limit is unchanged.

**Cache effect on the SEO workbook timing (not a code change).** The SEO workbook timing in the HTTP run (5.6 s → 1.7 s)
reflects the warm summary cache left on disk by earlier PDF runs. The workbook code and output are unchanged.

## 7. Before and after samples

Contact sheets of the 10K check's PDFs, made with `pdftoppm` at 45 dpi, are in `docs/implementation/phase-3-2/`:
`summary-{before,after}.png`, `seo_executive-…`, `seo_technical-…`, `page_seo-…`.

## 8. Known limitations

- **Glyph coverage.** The embedded fonts are the app's Latin and Latin Extended subsets.
  - Stored text in other scripts (Cyrillic, Greek, CJK and so on), or symbols such as "→" in evidence, falls back to
    a system font. That fallback can be drawn as Type 3 glyphs or look different by OS.
  - The report's own wording uses only covered glyphs, and a test enforces that.
- **"Pages counted for the score"** is still summed per problem. That is the score's definition, so it is labelled and
  shown next to the distinct-URL number, not changed.
- **Distinct counts are lower bounds** where a problem stores only examples of its pages (marked "at least"). Exact
  numbers would need every page stored, which is outside this phase.
- **Issue register examples** are up to 3 per rule, taken from the rule's first problem, with totals stated. Every
  page is in the SEO workbook.
- **Browser reuse (Q5)** is not done. Each PDF still starts its own Chromium (about 0.35 s). That can be revisited with
  the Report Centre if many PDFs are made in a row.
- **Visual check.** The samples were checked here with poppler at 45–70 dpi. The PDFs have not been opened in
  Acrobat, Preview or Edge on Windows or macOS.
