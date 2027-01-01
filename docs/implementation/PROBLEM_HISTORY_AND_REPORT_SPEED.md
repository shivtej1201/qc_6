# Problem history in Excel, and report speed

Two changes to the per-check reports:

1. **Problem history.** Each problem of a check is compared with the previous check: new, still open from before,
   came back after a fix, or fixed. It is shown with its age, how many checks found it, its pages then and now, and
   its type. The comparison is in the full audit workbook and the management report.
2. **Report speed.** The link rules in the CSV package run once per distinct link status instead of once per link
   placement, and the one-sheet export writes its page rows with XlsxWriter's typed calls. Both give output identical
   to before; the measurements are below.

## 1. Problem history

### Where it is

| Report | Sheets | Summary line |
|---|---|---|
| Full audit workbook | **History Summary**, **Problem History** (after QC Problems) | Executive Summary: *Compared with earlier checks* |
| Management report | **History Summary**, **Problem History** (after Tickets) | Dashboard, Key findings: one bullet |

The management report lists the first 5,000 problems on Problem History (`HISTORY_ROWS_MAX`). When there are more,
a note under the table gives the total and points to the full audit workbook, which lists every problem; History
Summary counts all of them.

### Problem History: one row per problem of this check or of the previous one

| Column | Meaning |
|---|---|
| Problem no., Severity, Problem, Type, Rule | The problem; Type is the rule's area (Content, Links, Security, Technical, ...). The wording is this check's own (migration 033). |
| Compared with the previous check | One of the six values below |
| Status now | The problem's status today: live by design, as in QC Problems (owner decision, Phase 3.1) |
| First found | When the first check that found it ran (a date cell) |
| Age (days) | From first found to this check; for a problem not found now, to the last check that found it |
| Checks found in | Completed whole-site checks of the site, up to this one, that found it |
| Checks in a row | How many checks in a row, ending with this one (or with the previous one), found it |
| Pages in previous check, Pages now, Change in pages, Trend | Pages counted for the problem (the check's page count record, Phase 3.4; distinct finding pages for older checks). Trend: Growing, Shrinking or Same, for problems in both checks |
| Owner, Ticket | As assigned today |

| Value | When |
|---|---|
| Still open from before | Found in this check and in the previous one |
| Came back after a fix | Found in this check, not in the previous one, but in an earlier one |
| New in this check | Found in this check and in no earlier one |
| Fixed in this check | Found in the previous check, and this check recorded it as confirmed fixed (lifecycle event `verified`) |
| Not found in this check | Found in the previous check and not in this one, but **not** confirmed fixed: for example its page timed out or was not checked again. It is never called fixed without that evidence |
| Found in this check (no comparison) | There is no earlier check to compare with (the site's first check, or a spot check, which is compared with nothing, as everywhere else in QC) |

Rows are ordered: still open from before, came back, new, found (no comparison), fixed, not found. Within each
group they are ordered by severity, then the oldest first, then the most pages.

### History Summary

For each severity (Critical, High, Medium, Low) and in all, it counts problems and page × problem pairs, now and in
the previous check:

- by comparison with the previous check (every value, zeros included, so nothing is hidden);
- all problems open now;
- open problems by age: 0-7, 8-30, 31-90, 91-180 and over 180 days;
- open problems by type, and problems fixed in this check by type.

### Where the figures come from

`qc6/problem_history.py` reads only what the checks recorded:

- `runs`: the site's completed whole-site checks and their times;
- `fix_counts`: each check's pages per problem;
- `findings`: the pages per problem, for checks recorded before page counts existed;
- `fix_events`: the `verified` events of this check;
- `fixes`: severity, rule, type, status, owner, ticket.

The previous check is `qc6.inventory.previous_check`, the same one the rest of QC compares with. A past check's
report keeps its own figures when it is built again later. Only Status now (and Owner and Ticket) show today's
values, as the QC Problems sheet does; `tests/test_report_correctness.py` checks this.

At 10K pages (20,197 problems), working out the history takes 0.25 s. The full audit workbook grows by 1.2 MB
(2.6 s), and the management report by about 0.2 MB, because it lists the first 5,000.

## 2. Report speed

### What already avoids repeat work (unchanged)

Duplicate work in the crawl itself was already removed. Each address is reduced to one key (`qc6.url_lists.dedup_key`:
lower-case scheme and host, no default port, no fragment, sorted query, tracking parameters removed). That key is
used for list intake, sitemap seeds and the spider. Each unique link destination is checked once, and its answer is
reused for every page that links to it. A destination that is also a source page is answered by that page's own
fetch.

On the 10K benchmark there are 429,970 link placements and 10,651 unique destinations. 10,651 checks were made and
419,319 answers reused (97.5 %). The crawl's time is set by the agreed request rate, which this work does not change.

### What changed

| Change | Where | Result |
|---|---|---|
| Link rules once per distinct input (`LinkIssueMemo`) | `engine/qcv5/reports/on_page_csv_packager.py` | The rules for a link depend only on its scope, element, validation, destination status, error and the page and link schemes. The answer is worked out once per distinct set of these and reused for the other placements. Malformed links are never reused, because their issue text quotes the link. Rows are read by column position, with no dict per row. Both caches are bounded (200,000 entries) |
| Typed cell writes for page rows | `qc6/export.py`, one-sheet export | Each page-row value goes straight to the `write_*` call XlsxWriter's `write()` would pick for it (XlsxWriter 3.2.9 is pinned). Empty text becomes a blank cell, and `{=…}` text still goes through `write()`, exactly as before |

### Measured at 10K pages (the 10K benchmark data, this container, separate processes)

| Report | main a8d27a6 | This change | Output |
|---|---:|---:|---|
| CSV package (the ZIP's files), 3 runs each | 20.4 s | 19.7 s (−3.6 %) | 19 of 19 files identical; 00 and 01 differ only in the generation time |
| One-sheet Excel, 2 runs each | 18.5 s | 16.9 s (−8 %) | 0 differing cells (value, type, number format, bold, fill, border); sheet XML identical after masking times |

### Measured and not changed

- **The full audit workbook** takes 31.6 s at 10K to write 2.8 million cells (plus 4.6 s to gather its data). About
  86 % of that time is inside openpyxl; QC's own per-cell code is about 14 %. A fast path for plain text cells saved
  1 % (within noise), so it was not kept.
- **Switching it to XlsxWriter** would not help. The one-sheet export, which already uses XlsxWriter, writes about
  2 million cells in 16.9 s, at a similar speed per cell. It would also reverse the Phase 3.3 decision that both
  libraries stay. The workbook is still saved after its first build (report cache R2: 35 s first, 4.8 s again).
- **`_validate_csv`** (2.5 s at 10K) reads each CSV back to check its encoding and column counts and to hash it for
  the manifest. It checks the file actually written, on purpose, so it stays.
- Request rates, worker counts, Excel writer defaults and compression are unchanged.

## Tests

| File | What it checks |
|---|---|
| `tests/test_problem_history.py` | Three checks over 40 days covering each value (still open, came back, new, fixed), age, checks in a row, pages then and now, trend and order. A timed-out page is not called fixed. The first check and a spot check. Both workbooks: the sheets, date cells and summary line. Two real crawls of the fixture site (3 product pages, then 6) through the management report. Age bands |
| `tests/test_csv_link_memo.py` | The memo gives exactly what `link_issues` gives, on 30,000 generated rows over every value the rules read (pages switching scheme, malformed links). With tiny caches it gives the same answers. A crawl-like case is reused (10,000 placements, at most 40 evaluations). Malformed link text is never reused |
| `tests/test_report_correctness.py` | A past check's management report rebuilt later is unchanged, apart from Status now (now blanked for the management report too, as for the other workbooks) |
| `tests/test_jobs.py` | The management report's sheet order now includes History Summary and Problem History |
