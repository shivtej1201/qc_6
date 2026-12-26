# Phase 5 — Reliability and performance

Two PRs, stacked on the Phase 4 audit branch (`audit/p4-product-consolidation`, docs only), which sits on Phases
3.5 → 3.4 → 3.3. None of them is merged.

| PR | Branch | Finding (Phase 4) | Kind |
|---|---|---|---|
| 5A | `reliability/p5-ticket-determinism` | **F3** (P1): ticket output could differ between two reads of the same data | backend + test |
| 5B | `reliability/p5-download-menu-feedback` | **F2** (P1): the "Download report" menu gave no feedback while a file was made | frontend + test |

Scope: the Phase 4 **P1** findings that need no product decision. F4 (turning Excel compaction on) is an owner
action after an Excel check; the P2 / P3 items and the two product decisions (F6 one home for the score, F10 the
Design system page) are left for the owner. No migration, dependency, API, scoring, crawl or fix-identity change.

## 5A — F3: ticket output is the same on every read

**Problem.** Several ticket queries took "the first" of tied rows without saying which, and Postgres may return tied
rows in any order:

| Query (`qc6/internal_tickets.py`, `qc6/smt_report.py`) | Tie | Now |
|---|---|---|
| A fix's finding detail / status / value for the listed addresses and the attachment (`LIMIT 1`, 5 places) | several findings of one fix in one check | `ORDER BY fd.id + 0 LIMIT 1` (constant `FIRST_FINDING`, see Speed) |
| Listed addresses (`WHERE rn <= 20`, 2 places) | no outer order at all | `ORDER BY gkey, rn`; rank ties broken by `f.id` |
| Ticket texts (`ARRAY_AGG(texts ORDER BY pages_affected DESC)`, 2 places) | fixes with the same page count | `…, id` added |
| Management report "how to fix / why" (`DISTINCT ON (gkey) … ORDER BY gkey, pages_affected DESC`) | same | `…, id` added |
| Attachment rows (`ORDER BY pages_affected DESC, subject`; pairs `ORDER BY subject, page_url`) | same subject | `…, f.id` / `…, fd.id` added |

When there is no tie, the same fix, finding or address is chosen as before. Only ties now have one answer (the lowest
id, the oldest).

**Evidence.** This made `test_report_cache_reuses_crawl_figures_but_reads_live_data_fresh` fail once in the Phase 3.3
full run (two management reports a second apart had different shared strings). The new
`tests/test_ticket_determinism.py` makes the ties on purpose and moves rows between reads (a finding deleted and
inserted again with the same id; a fix given a new row version):

| Test | Old queries | New queries |
|---|---|---|
| Listed-address detail, per-check and site-wide ticket lists, 3 reads | **fails** (the per-check list changed between reads of the same data) | passes, and shows the lowest id's detail |
| Texts of tied fixes (`_details`, `_details_of_run`, `_ticket_texts`), 3 reads | passes (this plan happened to keep the order) | passes, lowest id |

The second test still guards the fix: it would fail if the tie-breaker were removed and the plan changed.

**Speed (10K check, `p31perf`).** The first version used `ORDER BY fd.id LIMIT 1`. Measured before opening the
PR, it made Postgres walk the findings **primary key** and filter (8.5 ms per fix) instead of using the existing
`findings_fix (fix_id, run_id)` index:

| Endpoint (best of 5 after a warm-up) | Phase 4 tree | First version | Final (`+ 0`) |
|---|---|---|---|
| Tickets list for a check | 0.20 s | **0.72 s** | 0.21 s |
| Tickets list, site-wide | 0.21 s | **0.73 s** | 0.21 s |
| Tickets CSV | 0.21 s | **0.74 s** | 0.21 s |
| Ticket attachment (10K pages) | 1.13 s | **1.70 s** | 1.15 s |

`ORDER BY fd.id + 0` keeps the same rule (lowest id) but stops the planner from using the primary key for the order,
so it reads the fix's rows through `findings_fix` and sorts only those (0.2 ms per fix on the 300 largest fixes). No
index or migration was added. The reason is written beside the constant in `qc6/internal_tickets.py`.

**Output at 10K, Phase 4 tree against this branch:**

| File | Result |
|---|---|
| Tickets list (per check and site-wide, JSON), tickets CSV | identical apart from the server's own address written into the text |
| Ticket attachment (40,096 cells) | identical apart from that address |
| Management report (364,167 cells) | **3 cells differ**, all ticket texts where fixes tie: e.g. the broken-link text comes from one of 50 fixes with exactly 200 pages each; the old query happened to take id 61, the new one takes the lowest, id 3 |

That is the intended effect: a tie now has one answer instead of whatever order Postgres returned.

**Tests** (commit `5da0358`, this branch's code; only this document comes after it):

| Suite | Result | Category |
|---|---|---|
| `tests/test_ticket_determinism.py` (new, 2) | passed; test 1 **fails on the Phase 4 tree** (shown before the fix) | Tested locally |
| Ticket, jobs, report correctness, fix counts, remap, Excel presentation, API suites | 176 passed | Tested locally |
| Full backend suite (Postgres 16, Playwright UI tests included) on `5da0358` | **2,070 passed, 0 failed** (25 min 6 s) | Tested locally |
| Same suite after merging the Phase 3.4 Python 3.11 / 3.12 ZIP fix up the stack (one line in `qc6/xlsx_compact.py`) | CI on the PR (Python 3.12) | — |
| Lint (pyflakes) on changed files | clean | Tested locally |
| CI on the PR | pending | — |

## 5B — F2: the Download report menu shows its work

**Problem.** The menu on New check, Health & trends and All pages linked straight to files the server makes while you
wait (10K full audit workbook: about 31 s on a first build, Phase 3.5). Nothing showed, and a second click asked
again. The Reports screen already did this properly ("Preparing… N s", one at a time, the failure in words).

**Change.** One hook, `useMadeOnRequest` (`web/src/ui.tsx`), used by both the menu and the Reports screen. In the menu,
the Excel and PDF items are buttons that fetch the file with the app's headers. While one is made, every made-on-request
item is disabled, the item shows "Preparing… N s" (and a screen-reader status), and the file is saved under the
server's name. A failure is shown in words under that item. Streamed or stored files (CSV, complete report ZIP, crawl
file) stay plain links. The rows and hover look the same as before.

**Tests.** `web/src/views/__tests__/download-menu.test.tsx` (2):
- links stay links; one at a time; "Preparing… 0 s"; everything disabled, then enabled again;
- the failure is shown next to its item and the item can be tried again.

The existing Reports e2e test (made on request, "Preparing…", the PDF, a failure in words, "All reports" from the
menu) and the responsive test (every menu opened at every width) run against the shared hook.

**Also fixed: a layout flaw in the same menu.** responsive.css's touch-target rule (`main li > a[href]`,
`display: inline-flex`) outranks `.menu li a { display: grid }`. So every link in this menu ran its name into its
description ("CSVthe same, as plain text"); on `main` that is every item. `.menu li > a[href]` restores the menu's
own layout for the four links that remain (CSV, complete report, crawl file, All reports). The 24 px minimum height
still applies, and the responsive test checks it.

![Download report menu at 10K: the management report says "Preparing… 3 s", the other made-on-request items are
dimmed, CSV and ZIP stay ready](phase-5/download-menu-preparing-10k.png)

**Tests** (commit `892ac32`, this branch's code and rebuilt `web/dist`; only this document comes after it):

| Suite | Result | Category |
|---|---|---|
| `download-menu.test.tsx` (new, 2) and the rest of Vitest | 79 / 79 passed | Tested locally |
| `tsc`, `npm run build` (committed `web/dist` rebuilt) | passed | Tested locally |
| `test_e2e_reports.py`, `test_e2e_responsive.py` (every menu at every width, 24 px targets), `test_e2e_ui.py` | 23 passed | Tested locally |
| Full backend suite (Postgres 16, Playwright UI tests included) | **2,070 passed, 0 failed** (24 min 54 s) | Tested locally |
| 10K, in the browser | "Preparing… N s", one at a time, other items disabled, file saved; links show name above description | Tested locally |
| CI on the PR | pending | — |

## Not done

- F4: an owner action (Excel check, then `QC6_XLSX_COMPACT`).
- P2 / P3 findings and the owner decisions F6, F10.
- No other performance work: the ticket queries were measured and brought back to their old times (5A, Speed).
