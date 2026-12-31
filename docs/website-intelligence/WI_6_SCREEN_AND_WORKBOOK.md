# Website Intelligence — WI-6: Components screen and component workbook

## Components screen (Intelligence → Components)

The screen has these parts:

* **Status table.** Per component: its type, the number of pages, and pages per status (Present, Broken, Missing,
  Data mismatch, Not verified, Unknown) on the latest check that has results, plus how many of those pages were in
  the browser sample.
* **Component score.** The WI score, shown apart from the SEO score. With nothing decided it says *not scored yet*;
  it never shows 100 for no evidence.
* **Prices across sources.** Per price / EMI component: pages consistent, mismatched and not compared (fewer than two
  sources), and the mismatched pages with each source's amount.
* **Finance components.** Auto-lead yes / no / unknown with the reasons for unknown, and pages where plans were
  returned. Yes and no come only from the configured signal.
* **Edit definitions.** A YAML editor over `GET/PUT /api/v2/sites/{id}/wi/components`. The definitions are validated
  on the server: selectors, API fields and signals. When nothing is defined yet, the editor opens with a neutral
  example.

## Component workbook (Report Centre → "Component intelligence (Excel)")

The workbook can be made for any finished check that has component results. Its sheets:

| Sheet | Rows |
|---|---|
| Summary | WI score (labelled as separate from the SEO score); per component: type, pages, pages per status |
| Pages | one per page and component: status, each view, browser sample, client-only, hidden, why not verified, text found |
| Prices | price / EMI pages: consistent / no / not compared, sources compared, each source's amount |
| Finance | finance pages: auto-lead, why unknown, plans returned, plan values |
| Interactions | click results: clicked, passed / failed, what happened |
| API calls | the page's own calls: method, endpoint (no query string), outcome, HTTP status, time, fields missing |
| Analytics | dataLayer event and key names with the number of pages (names only) |

How large and empty checks are handled:

* **Nothing is cut.** A list longer than 1,000,000 rows continues on "Pages (2)", "Pages (3)" and so on. A test
  checks that every row is written.
* Every sheet is always present, in the same order. An empty sheet says why it is empty.
* The rows are read from the database in pages and written with XlsxWriter's constant-memory mode. The shared look
  comes from `qc6.xlsx_style`.

The Reports screen's `can.components` flag is true for finished checks with component results.

## Not in this step

* Screenshots: the 500 MB evidence cap (D5) applies when screenshots are added.
* Microsoft Excel itself was not used to open the workbook; it was read back with openpyxl in tests.
