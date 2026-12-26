# Phase 3.3.0 — Excel presentation audit (read-only)

Base: `main` at `63de2b1` (merge of PR #104, Phase 3.2). Branch `report/p3-3-excel-presentation`. No source code was
changed for this audit. Libraries in use: `openpyxl==3.1.5`, `XlsxWriter==3.2.9` (no change proposed).

Data: the 10K benchmark check (site 1, run 1, 10,000 pages, 10,651 unique links, 429,970 links on pages; DB `p31perf`).
The six main workbooks are the Phase 3.2 benchmark files, which are cell-identical to `main`. The report-package
workbooks were built for this audit by calling `report_package.build_files()` on the same check.

How the facts below were collected:

- `p33inspect.py` reads every sheet's XML as a stream: rows, cells, columns, freeze pane, autofilter, column widths,
  header style (bold, fill, wrap), number format of every numeric cell, hyperlinks, conditional formats, merged cells,
  print setup, document title and creator. It also flags text cells that look like numbers, dates or URLs.
- Screenshots: each workbook was cut to its first 40 rows per sheet (styles, widths and panes kept), converted to HTML
  with LibreOffice 7 and captured with Chromium. They show layout, widths, header styling and number display. They do
  not show Excel's own rendering, freeze panes or filter buttons; those come from the XML facts.
  Images: `docs/implementation/phase-3-3/a-management-and-one-sheet.png`, `b-full-audit-and-seo.png`,
  `c-package-ticket-nondomain.png`.

## 1. Workbook and sheet inventory

| Workbook (route / place) | Writer | Library, mode | Sheets | Rows at 10K | Gen time | Size |
|---|---|---|---|---|---|---|
| Management report (`export.xlsx?kind=management`, package `Crawl_Summary.xlsx`) | `qc6/smt_report.py` | XlsxWriter, normal | 5 | 30,261 | 16.0 s | 1.33 MB |
| Full audit workbook (`export.xlsx?kind=workbook`) | `qc6/workbook.py` | openpyxl write_only | 25 | 208,437 | 29.1 s | 9.66 MB |
| One-sheet report (`export.xlsx`) | `qc6/export.py` | XlsxWriter, constant_memory | 1 | 167,053 | 15.7 s | 6.18 MB |
| Non-domain audit (`/runs/{id}/non-domain.xlsx`, package) | `qc6/host_audit.py` via `report_package._Xlsx` | XlsxWriter, constant_memory | 5 | 30,029 | 5.0 s | 2.03 MB |
| SEO workbook (`/runs/{id}/seo/report.xlsx`) | `qc6/seo_report_render.write_xlsx` | XlsxWriter, constant_memory | 8 | 20,371 | 1.7 s | 0.75 MB |
| Ticket attachment (`/internal-tickets/{tid}/attachment.xlsx`) | `qc6/internal_tickets.py` | openpyxl write_only | 2 | 10,048 | 0.75 s | 0.22 MB |
| Package `Issue_Summary.xlsx` | `qc6/report_package.py` | XlsxWriter `_Xlsx` | 2 | 16 | — | 7 KB |
| Package `URL_Audit.xlsx` | same | same | 2 | 31,304 | — | 1.42 MB |
| Package `Image_Audit.xlsx` | same | same | 2 | 4 | — | 6 KB |
| Package `Schema_Audit.xlsx` | same | same | 2 | 20,002 | — | 0.70 MB |
| Package `Page_Weight_Audit.xlsx` | same | same | 3 | 12,010 | — | 0.48 MB |
| URL list (`/lists/{lid}/urls.xlsx`) | `qc6/jobs.py urls_xlsx` | XlsxWriter, constant_memory | 1 | list size | — | — |

The whole report package (seven workbooks plus 19 CSVs) took 20.1 s at 10K. Times for the six main workbooks come from
the Phase 3.2 benchmark over HTTP (`p32b-new/baseline.json`).

Readers only (not in scope): `qc6/intake.py`, `qc6/url_lists.py`. Shared helpers: `qc6/sheet_safe.py` (formula-safe
text) and `qc6/sheet_dates.py` (`DATE_FORMAT = 'dd mmm yyyy hh:mm "UTC"'`).

## 2. Findings by topic

### 2.1 Headers, freeze panes and filters

| Workbook | Header style | Freeze row 1 | Autofilter |
|---|---|---|---|
| Management report | Bold, dark fill, white, wrap (Calibri 10) | yes on list sheets; Pivot Summary at row 4; Dashboard none (correct) | yes on list sheets |
| Full audit workbook | Bold, `#E6ECEF` fill, wrap | 23 of 25 (not Summary, Ops Ticket; both are key/value sheets) | 15 data sheets; header-only sheets none |
| One-sheet report | Bold, fill | **no freeze** (header block of ~25 rows above the table) | yes on the detail table |
| SEO workbook | **Bold only, no fill, no wrap** | yes, all 8 | yes where rows exist |
| Ticket attachment | Bold, `#DDF1EF` fill | **no freeze** | **no filter** on Affected pages (10,000 rows) |
| Package / non-domain (`_Xlsx`) | Bold, `#DDF1EF` fill, border, wrap | yes | yes |

Findings:

- **H1.** The ticket attachment's `Affected pages` sheet (10,000 rows) has neither a frozen header nor a filter.
- **H2.** The one-sheet report has no freeze. Its table starts below a summary block, so a freeze has to sit at the
  table's header row, not row 1.
- **H3.** The SEO workbook's headers are bold with no fill and no wrap, unlike every other workbook. Long headers such
  as "Pages with a conclusive answer" set the column width.
- **H4.** Four header colours are in use: `#0B4D3E`/`#2C6E5E` (management), `#14202A` with `#E6ECEF` (one-sheet, full
  audit), `#DDF1EF` (package, ticket) and none (SEO).

### 2.2 Column widths and row heights

- Every writer sets fixed widths; none measures content (write_only / constant_memory cannot go back, and that is
  correct at this size). Widths are listed per header in each writer, so the same column ("URL", "Found on (pages)")
  has different widths in different books.
- **W1.** Several sheets give widths to only some columns; the rest stay at Excel's 8.43 default. Examples: Schema
  Audit `Pages` (3 widths for 17 columns), SEO `Pages` (3 for 14), Business / Language Summary in the full audit (3 of
  7), Destination Issues (12 of 19).
- **W2.** No writer sets row heights; wrapped headers grow by themselves in Excel. LibreOffice shows long "What to do"
  and "Fix" text wrapping in data rows (screenshot b: Redirects, SEO problems). That is the cell's wrap style on long
  text, not an error, but it makes 10,000-row sheets tall. Wrap belongs on headers and on a small set of prose columns.

### 2.3 Number, date, percentage and URL formats

Counted over every numeric cell in each workbook:

| Workbook | Numbers in `General` | `#,##0` | Date format | Percent |
|---|---|---|---|---|
| Management report | 90,934 | 87 | 0 | `0.0%` / `0%` on Pivot Summary |
| Full audit workbook | 510,149 | 0 | 51,201 | none |
| One-sheet report | 166,824 | 187,434 | 10,200 | none |
| SEO workbook | 20,961 | 0 | 3 | none |
| Package / non-domain / ticket | 360,638 | 0 | 0 | none |

- Dates are real date cells with the shared `sheet_dates.DATE_FORMAT` (Phase 3.1). No date was found stored as text.
- **N1.** Counts are `General` almost everywhere outside the management and one-sheet reports, so 10,000 shows as
  `10000` (screenshot b, full audit Summary). `#,##0` on count columns fixes the display without changing the value.
- **N2.** Numbers stored as text: only one case, the Pivot Summary status-code labels (20 cells such as `404`). These
  are category labels in a pivot, so text is defensible; keep, and record the reason.
- **N3.** Ratios: the page-weight sheets hold MB with 1–2 decimals in `General`; the SEO `Rules` sheet has no
  percentages. No ratio is stored as text.
- **N4.** URLs are plain text in every workbook except the management report (440 `write_url` cells on Pivot Summary
  and Non-200 Responses). All the XlsxWriter books set `strings_to_urls=False` on purpose.

### 2.4 Hyperlinks

- Excel allows at most **65,530 hyperlinks per worksheet**. The large URL sheets exceed it: QC Problem Pages has
  196,783 URL cells, one-sheet 196,786, URL_Audit "Problem links by component" 83,250. Linking every URL is not
  possible there and would add 30–60% to file size and write time.
- **L1.** Proposal: link URLs only on sheets with at most 10,000 data rows and one URL column linked per sheet. Keep
  bigger sheets plain, and say so in the sheet's metadata note. Links also add relationship parts, which Phase 3.4
  will measure.
- **L2.** Internal links: no workbook has a contents sheet with links to its sheets. The full audit (25 sheets) needs
  one most.

### 2.5 Conditional formatting

- Used in the management report (Pivot Summary 4 rules, Tickets 1) and the one-sheet report (severity, 4 rules).
  Nowhere else.
- Severity and priority columns appear in the full audit (QC Problems, Tickets), SEO (`Rules`, `SEO problems`) and
  package Issue_Summary with no colour.
- **C1.** Proposal: one shared severity rule set (critical/high/medium/low, plus P1–P4), using text-match conditional
  formats on the column range. That is one rule per sheet, not per cell, so it costs nothing at 156K rows and does not
  change any value.

### 2.6 Empty sheets

| Sheet | Today |
|---|---|
| SEO `Canonical`, `Mobile`, `Hreflang` | Header only, no message (screenshot b) |
| Full audit `Broken Images`, `Pages Not OK`, `Source Page Issues`, `Images (Unique)`, `Image Issues` | One row with a message, e.g. "No broken images." |
| Package `Image_Audit` | One row: "No images were found on the pages of this check." (keeps checked vs not checked apart) |
| Non-domain `External URLs`, `Hosts` | Header plus 1 row |

- **E1.** The three empty SEO sheets give no reason: "no canonical problems" and "not checked" look the same. The
  full audit and package already use a message row. Proposal: one empty-state helper that writes the message in A2,
  in italics, and keeps "none found" apart from "not checked".

### 2.7 Metadata

- Document title: only the management report (`QC report - <host> - check #N`) and the one-sheet report. Creator: `QC V6`
  in the management report, empty or missing elsewhere.
- **M1.** No workbook says on a sheet which site, which check, when it was made, and which health formula, except the
  management Dashboard, one-sheet header, SEO Summary and full audit Summary. The package files and the ticket
  attachment have no such block, so a forwarded file loses its context.
- Proposal: the same document properties everywhere (title, subject, creator `QC V6`, keywords `check #N`) and, in
  books with no summary sheet, a short `About` sheet. The ticket attachment already has one.

### 2.8 Print setup

- Landscape and fit-to-width: management Dashboard and the one-sheet report only. Header/footer: one-sheet only. No
  print titles (repeat header row) anywhere.
- **P1.** Proposal: landscape, fit to one page wide, repeat row 1, and a footer with the sheet name and page number on
  every list sheet. These are sheet settings, so they do not grow with the row count.

### 2.9 Charts

- Management Dashboard: 4 charts. One-sheet report: 1 (problems by severity). Nowhere else.
- Real data that could carry a small chart: SEO workbook Summary (problems by severity, element results),
  Issue_Summary (pages by issue type), Page_Weight `By template`. Charts must be skipped when every value is zero or
  the data was not collected, so that no chart is drawn for missing data.

### 2.10 Large sheets

- Largest: one-sheet 167,053 rows; full audit `QC Problem Pages` 156,828 rows. Both are far below 1,048,576. The
  package `_Xlsx.sheet()` and `export.py` already split at `EXCEL_MAX_ROWS`.
- Full parse of the full audit with openpyxl peaks at 1,142 MB (32 s). That is what any consumer that loads it fully
  pays. Excel itself is faster, but it is the reason to keep large-sheet formatting column-based, not per cell.
- Rules for large sheets: a column format set once with `set_column` / column dimensions, not on every cell; one
  conditional-format rule per range; no per-cell hyperlinks above the threshold; no auto-fit measuring.

### 2.11 Duplicate formatting implementations

Seven writers each define their own formats:

| Writer | Header | Colours / fonts | Widths | Freeze/filter |
|---|---|---|---|---|
| `smt_report.py` | `add_format` dict, 28 xf | `BRAND, INK, MUTED, SAND, LINE` constants, Calibri 10 | per-sheet lists | own |
| `export.py` | `add_format` with `INK, MIST, LINE` | own constants | own list | own (no freeze) |
| `report_package._Xlsx` | `#DDF1EF`, border, wrap | literal | `width` map by header | own |
| `seo_report_render.write_xlsx` | bold only | none | own | own |
| `jobs.urls_xlsx` | bold only | none | own | none |
| `workbook.py` | openpyxl `Font`, `PatternFill` `14202A` / `E6ECEF` | literal | `column_dimensions` | own |
| `internal_tickets.py` | openpyxl `Font(bold)`, `DDF1EF` | literal | `column_dimensions` | none |

Two libraries are in use, so one style module has to emit both XlsxWriter format dicts and openpyxl style objects
from one set of tokens.

## 3. Generation time and memory (10K, before)

| Workbook | Gen (HTTP) | Server peak delta | Size | openpyxl parse (read-only / full) | Full-parse peak |
|---|---|---|---|---|---|
| Management | 16.0 s | +114 MB | 1.33 MB | 1.6 s / 3.1 s | 196 MB |
| Full audit | 29.1 s | +70 MB | 9.66 MB | 32.0 s / 32.2 s | 1,142 MB |
| One-sheet | 15.7 s | +25 MB | 6.18 MB | 13.6 s / 21.7 s | 753 MB |
| Non-domain | 5.0 s | +16 MB | 2.03 MB | 5.1 s / 7.3 s | 275 MB |
| SEO | 1.7 s | +41 MB | 0.75 MB | 2.0 s / 3.1 s | 232 MB |
| Ticket | 0.75 s | +29 MB | 0.22 MB | 0.5 s / 0.5 s | 232 MB |
| Report package (all files) | 20.1 s in-process | 49 MB process peak | 6.0 MB of xlsx | — | — |

Phase 3.3 will be re-measured with the same harness. Budget proposed: no workbook slower than +10% in generation time
or larger than +10% in size, except where hyperlinks are added (to be reported on their own).

## 4. Proposals

**D1 — Shared Excel design system** (`qc6/xlsx_style.py`, new):

- One set of tokens: header fill and ink, border, body font and size (Calibri 10), severity colours, number formats
  (`COUNT = '#,##0'`, `DECIMAL = '#,##0.0'`, `PERCENT = '0.0%'`, `BYTES_MB = '#,##0.00'`, `DATE =
  sheet_dates.DATE_FORMAT`), and standard widths by column kind (url 60, text 40, short 14, count 12, date 18).
- Adapters: `xw_formats(workbook)` returns cached XlsxWriter formats; `op_styles()` returns openpyxl named styles.
- Sheet helpers for both libraries: `list_sheet(header, kinds)` (header row, freeze A2, autofilter, widths, column
  formats, print setup), `empty_state(ws, message)`, `severity_rules(ws, col, n)`, `doc_properties(wb, run)`.
- Each writer keeps its own data and order; only presentation moves into the module.

**D2 — Sheet usability:** freeze and filter on every list sheet (fixes H1, H2), widths for every column (W1), wrap
only on headers and named prose columns (W2), `#,##0` on counts (N1), severity colours (C1), print setup (P1).

**D3 — Workbook-specific:**

- Full audit: a `Contents` sheet with internal links and row counts (L2).
- SEO workbook: same header style as the rest; empty-state messages for Canonical, Mobile, Hreflang (E1).
- Ticket attachment: freeze and filter on Affected pages.
- One-sheet: freeze at the table header row.
- Package files: doc properties and an `About` sheet (M1).
- Management report: keep its look (brand Dashboard); align colours to the shared tokens.

**D4 — Charts only on real data:** SEO Summary (problems by severity), Issue_Summary (pages per issue type), skipped
when every value is zero or the data was not collected. No chart in the large list books.

**D5 — Hyperlinks:** one URL column linked on sheets with at most 10,000 data rows; never above the 65,530 limit;
the rule is written in the sheet note.

**Not proposed:** no change of library; no compression (Phase 3.4); no Report Centre (Phase 3.5); no value converted
to text; no row limits or truncation; no removed sheets or columns; no CRM or sales fields.

## 5. Risks

| Risk | Mitigation |
|---|---|
| Styling per cell on 156K-row sheets slows generation and grows `styles.xml` | Column formats and range rules only; benchmark at 10K with xf count |
| Two libraries drift apart again | One token module with adapters for both, and a test comparing the two outputs' header style |
| Tests or users that read cells by position break if rows move | No row inserted above existing tables; every data sheet keeps its name; a new `About`/`Contents` sheet changes sheet positions only, and where it goes is question 2 below |
| Hyperlinks blow the per-sheet limit or inflate files | Row threshold and limit check in the helper; size reported separately |
| Charts on empty data mislead | Skip rule with a test |
| Formula-safe text (SEC-1B) weakened by new helpers | Helpers write through the existing `sheet_safe` paths; the SEC tests stay as they are |
| Excel on Windows/macOS renders differently from LibreOffice | Final check in real Excel by the user, listed as open; the XML facts are tested in CI |

## 6. Tests proposed

- Per workbook (built from the existing fixtures): every list sheet has freeze at A2 (or the table header row),
  autofilter over the full range, a width for every column, a styled header.
- Number formats: count columns carry `#,##0`; dates keep `DATE_FORMAT`; no numeric value comes back as a string (cell
  type check over whole sheets).
- Value identity: the Phase 3.1 comparison (`p31compare2.py` approach) between before and after, with zero
  unexpected value differences in all workbooks; only styles may change.
- Empty states: an empty canonical/mobile/hreflang check writes the message; not-checked is worded differently.
- Hyperlinks: sheets at or under the threshold have links; above it none; never over 65,530.
- Charts: present with data, absent when all values are zero.
- Metadata: title and creator set on every workbook.
- Styles: `cellXfs` count stays small (regression guard, e.g. under 40 per book).
- 10K benchmark: time, peak memory, size, sheets, rows, cells, styles, charts and hyperlinks per workbook, before and
  after.

## 7. Approval needed

Implementation starts only after approval of D1–D5. Questions for the owner:

1. Hyperlink threshold of 10,000 rows per sheet (D5), or no new hyperlinks at all?
2. A `Contents` sheet added first in the full audit workbook (moves the other sheets one position right), or last?

## 8. Outcome (implementation, branch `report/p3-3-excel-presentation`)

Details, measurements and exceptions: `PHASE_3_3_EXCEL_PRESENTATION.md`.

| Finding | Outcome |
|---|---|
| H1 ticket attachment: no freeze, no filter | Done: frozen header, filter, widths, links |
| H2 one-sheet: no freeze | Changed: column A frozen. The table header is ~10,200 rows down at 10K, so a header-row freeze is impossible |
| H3 SEO header bold only | Done: shared header |
| H4 four header colours | Done for every list sheet; the management report keeps its brand look on purpose |
| W1 widths missing | Done: a width for every column |
| W2 row heights | Done: header row 30 pt with wrap; data rows left to Excel |
| N1 counts in General | Done: `#,##0` on integer counts; identifiers and codes unchanged |
| N2 Pivot status labels as text | Kept as text (category labels), as recommended |
| N3 ratios | No change needed |
| N4 / L1 URLs as text | Done: links on sheets with ≤10,000 rows (configurable), never above 65,530 |
| L2 no contents sheet | Done: Contents first in the full audit |
| C1 severity colours | Done: Severity, Priority and SEO-state rules |
| E1 SEO empty sheets | Done: "nothing to compare in this check" vs "not tested: no relationship data" |
| M1 metadata | Done: properties everywhere; About sheet (last) in package books without a Summary |
| P1 print setup | Done on every list sheet |
| D4 charts | Done: SEO Elements (results by state) instead of the proposed "problems by severity" on Summary (that needs derived cells); Issue_Summary pages per issue type |
