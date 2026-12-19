# SEO-1d: SEO reporting (audit and design)

Scope, from the approved roadmap:
- page and site SEO report sections;
- an executive PDF, a technical PDF and an Excel workbook;
- report history and comparison.

Constraints:
- Reuse the existing report infrastructure, and never invent evidence.
- Escape spreadsheet formulas, keep large exports off the event loop, and cache only immutable data.
- No change to rules, severities, scoring or crawler semantics.

## 1. Audit: what already exists

| Piece | Where | Reused for |
|---|---|---|
| Executive summary HTML and PDF | `qc6/report.py` | `to_pdf`: local Chromium, at most two PDFs at once (`_pdf_lock`), no external loads. The page styles. `REPORT_CSP` on HTML responses. |
| Exact-input cache | `qc6/report_cache.py` | Keyed on the crawl file's identity (size, mtime, WAL size) plus hashed arguments. Single-flight, bounded, runs in threads. |
| Excel writing | `qc6/export.py`, `qc6/workbook.py`, `qc6/report_package.py` | XlsxWriter with `strings_to_formulas/urls/numbers` off; `_cell` adds an apostrophe before `= + - @` (and tab / CR in `export.py`). |
| Report ZIP queue and history | `report_package.py`, `reports` table | (Pattern only: the SEO files are small and made on request.) |
| Check comparison | `qc6/compare.py` | (Pattern only: fixes between two checks.) |
| Per-page SEO states and evidence | `qc6/seo_status.py` (`derive`, `rule_state`, `page_status`, `_read_record_bulk`) | The single source of truth for each rule's state on each page. Site figures are counts of those same states. |
| Relationships | `qc_seo_relations` (SEO-1c) | Canonical, mobile and hreflang patterns. |

**Gap:** there is no site-wide SEO aggregation. Nothing counts the five states per rule and category across a check's
pages, and no report or export shows the 12 SEO elements, the relationship patterns or SEO history.

## 2. Design

**`qc6/seo_report.py` (new): one summary per check, computed from stored data only.**
- `summary(pool, run_id, site)` gathers what it needs:
  - the check's pages and outcomes;
  - its findings (rule, page, severity);
  - the capped fixes;
  - the SEO record (`_read_record_bulk`);
  - each page's stored facts, scan, content type and elements, read in bulk.
- It then runs `seo_status.rule_state` / `category_state` for every page × rule. The site figures are therefore exactly the
  per-page states the page screen shows, counted. Nothing is estimated, and a page or rule without evidence counts as
  NOT_TESTED (never PASS).
- Sections:
  - **check:** id, kind, status, created / finished times, whole, spot, cut, extraction and relationship record versions;
  - **coverage:** pages in the check, pages with an SEO record, HTML pages extracted, pages without an answer by reason;
  - **distribution:** per category and per rule, pages in each of the five states, plus `scored`;
  - **canonical patterns:** canonical none / self / same host / other host, from facts; relationship verdicts;
    loop and shared-canonical findings;
  - **mobile and hreflang:** pair verdicts; hreflang pages by verdict; annotations counted and mismatched;
  - **top issues:** SEO fixes found in the check, by severity then pages, with `scored`;
  - **recommendations:** the top issues' own stored fix texts (`_advice`), never new text.
- Cached with `report_cache.cached` only when the check is finished (completed, failed or cancelled). The key holds the
  `coverage.db` identity and the run id; findings of a finished check don't change. A running check is never cached.

**Outputs.** All are made in a thread; PDFs go through the existing semaphore.
- `GET /api/v2/runs/{id}/seo/summary`: the JSON.
- `GET /api/v2/runs/{id}/seo/report.{html|pdf}?audience=executive|technical`:
  - executive: the score caveat (SEO rules shown, which are scored), state distribution by element, top issues,
    recommendations, coverage;
  - technical: also every rule's distribution, the canonical, mobile and hreflang patterns, and up to 3 example
    pages per top issue with their stored evidence detail.
- `GET /api/v2/runs/{id}/seo/report.xlsx`. Sheets:
  - Summary, Elements, Rules, Top issues;
  - Pages (one row per page × 12 element states);
  - Canonical, Mobile, Hreflang (the relationship records; hreflang items as stored).
  - XlsxWriter constant memory, formula escaping, a temp file streamed and deleted after sending.
- `GET /api/v2/runs/{id}/seo/page-report.{html|pdf}?url=`: the page's 12 cards, its evidence and its related pages
  (`page_status`).
- `GET /api/v2/sites/{id}/seo/history`: the site's finished checks with state totals (summaries computed or cached).
- `GET /api/v2/sites/{id}/seo/compare?a=&b=`: per rule and per element, the pages in each state in A and B and the
  change.
  - A rule absent from the older check's record reads NOT_TESTED there (`rule_newer`), so a comparison never shows an
    invented PASS for a rule that didn't exist yet.

**States of a check.**
- No check: 404 "no check".
- Queued, running, pausing or paused: 409 "not finished; the report is made when the check ends".
- Failed or cancelled: the report is made, with a banner "this check did not finish". The record (whole = false or
  absent) makes site-wide and unrecorded rules NOT_TESTED.
- Spot or cut (partial): a banner, and site-wide rules NOT_TESTED, as on the page screen.
- Historical: each report names its check id and times. The generation time is printed separately.

**UI.** A "SEO report" panel on the SEO screen (or the check page):
- downloads: executive PDF, technical PDF, Excel;
- the check's distribution by element, with Not scored chips;
- the history table and a two-check comparison.

**Limits.**
- One summary at 10K pages runs about 1.4M `rule_state` calls in a thread; measured in the PR.
- The Pages sheet has one row per page, which at 10K is far below Excel's row limit.
- Larger checks are not in scope: benchmarks stop at 10K.
