# Phase 3.1: report correctness

**Scope:** findings D1–D5 of `PHASE_3_REPORTING_AUDIT.md` (section 6), the owner's three decisions of 23 December 2026,
and the tests the audit found missing (run isolation, cross-report reconciliation). Nothing else: no presentation,
size or UI work (Phases 3.2–3.5), no change to crawling, rules, fix identity, the score formula or its weights.

## What changed

| # | Finding | Fix | Files |
|---|---|---|---|
| D1 | Ticket figures in a past check's reports were the site's current ones | `internal_tickets.list_for_site(run_id=N)` reads the tickets found in check N with that check's figures only: fixes found in N, pages from N's `fix_counts`, addresses and example pages from N's findings, regressed in N (`fix_events`), last seen = N. State is never "closed" (each was found in N). Ticket numbers, "raised as" and page-type names stay current: they name the ticket. The counts the check e-mail shows ("N issue tickets for this check") are now that check's too | `qc6/internal_tickets.py` |
| D1 | Problem titles carry a page count ("3 Product pages have…"), and `fixes.title` is rewritten by every check, so a past check's reports showed the newer count | Owner decision: store each check's wording. Migration 033 adds `fix_counts.title` (nullable), written with the count record. Per-check problem rows (one-sheet export, CSV, full audit workbook, SEO workbook, past-check summary) read `COALESCE(fix_counts.title, fixes.title)`: checks recorded before 033 show the fix's title, as before. SEO summary cache version 2 → 3 | `qc6/db/migrations/033_fix_counts_title.sql`, `qc6/workers/analysis.py`, `qc6/crawl_file.py`, `qc6/export.py`, `qc6/repo/pages.py`, `qc6/report.py`, `qc6/seo_report.py` |
| D1 | The Status column of a past check's problem list is the fix's status today | Owner decision: keep it live and say so. Header "Status" → **"Status now"** (one-sheet export, CSV, full audit workbook) | `qc6/export.py` |
| D2 | One-sheet export labelled the score "qcv6-health-1.0" (the formula in use is 2.0) | The label reads the formula stored with that check's score (`score_snapshots.formula`) | `qc6/export.py` |
| D3 | Full audit workbook wrote 156,626 HTTP statuses as text ("QC Problem Pages", Answer) | Written as numbers, as the one-sheet export already did; "no answer" stays text | `qc6/export.py` |
| D4 | No real date cells; dates as text in four styles (51,201 in the full audit workbook alone) | `qc6/sheet_dates.py`: every date in the full audit workbook, the one-sheet export and the SEO workbook is a real Excel date cell, in UTC, shown as `23 Dec 2026 09:18 UTC` (format `dd mmm yyyy hh:mm "UTC"`). CSV files keep their text dates | `qc6/sheet_dates.py`, `qc6/workbook.py`, `qc6/export.py`, `qc6/seo_report_render.py` |
| D5 | Non-domain audit showed "0.1" as the primary domain of an IP-address site; bracketed IPv6 hosts broke host parsing | An IP address is its own domain; ports and IPv6 brackets are stripped the same way everywhere in the audit. Domain names are unchanged | `qc6/host_audit.py` |
| — | Empty outputs | Owner decision: keep `Image_Audit.xlsx` and say why ("Images were not checked in this check." / "No images were found on the pages of this check."). Every sheet of the package and of the non-domain audit now has a note when it has no rows (8 sheets had none, including the non-domain audit's Hosts sheet, found by the new test) | `qc6/report_package.py`, `qc6/host_audit.py` |

The migration is additive (one nullable column, `ADD COLUMN IF NOT EXISTS`); rollback is in its header.

## Behaviour a reader will notice

- A past check's Excel and CSV files now show that check's ticket figures and problem wording, and keep showing them
  after later checks. Files built before this change are not rebuilt; a new download is.
- The check e-mail's ticket line counts that check's tickets; "closed" there is 0 (a ticket of a check was found in it).
- Dates in the three workbooks sort and filter as dates. Someone who pasted those cells as text elsewhere gets dates.
- The full audit workbook's HTTP status column sorts numerically.

## Tests

New: `tests/test_report_correctness.py` (35 tests, one fixture of two checks):

- **Run isolation:** every per-check report of check 1 (tickets and their counts, management report, full audit
  workbook, one-sheet export, CSV, non-domain audit, SEO workbook, summary figures) is built, a second check finds the
  same problems on twice the pages, a fix is marked won't fix, and the reports are built again and compared cell by
  cell. Only the build-time cell and the "Status now" column (live by decision; asserted separately) may differ.
  Before this change the ticket comparison failed ("1 URL on 6 pages" for a check that had 3) and 74 title cells did.
- **Reconciliation:** pages, unique links, broken links and link occurrences agree across the management report, the
  full audit workbook, the one-sheet export and the SEO workbook; the score agrees across reports and equals the
  approved weights (35/25/20/10/10) times its five parts; problems per severity and their counted pages agree; the
  ticket lists agree.
- **D2–D5**, stored titles (and the fallback for checks before 033), and "no sheet of the package is silently empty".

Changed: `tests/test_export.py` asserted the old "qcv6-health-1.0" label; it now asserts the check's stored formula
and that the old label is gone.

## Results

Run locally on this tree (Python 3.13, Postgres 16):

- `tests/test_report_correctness.py`: 35 passed.
- The existing report tests (`test_export`, `test_host_audit`, `test_seo_report`, `test_sheet_safe`,
  `test_reports_screen`, `test_fix_counts`, `test_report_score`, `test_report_cache`): 135 passed, before the stored-title
  and empty-sheet changes; re-run as part of the full suite.
- Full backend suite: **pending** at the time this was written (running; the PR states the result).
- 10K measurement of the changed queries (per-check tickets, the per-check title join): **pending**.
