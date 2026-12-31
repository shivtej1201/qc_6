# From crawl end to the Excel files: the wait, and a 1,000 pages a minute speed

Follows [SPEED_50K.md](SPEED_50K.md). Same generated 50,000-page site (2,149,970 link rows, 441,289 findings,
50,253 fixes), same machine (4 cores), PostgreSQL 16, `scripts/bench_capacity.py` at 200 requests a second so the
crawl is not held back by the rate limit.

## What happens between the last page and the Excel files

1. **Per-check CSV package** (18 CSVs and the issue tables): about 96 to 110 s at 50K, almost all single-thread
   Python. The 03 file alone writes 2.1 million rows.
2. **Link facts** (links to Parquet): about 19 s. **Page weight** (asset sizes): about 17 s.
3. **Import** into the main database (pages, problems, link intelligence, fixes, score): about 83 to 95 s.
4. **Report ZIP**, queued when the check finishes: the management report (about 28 s), then the workbooks (about
   59 s), then the ZIP itself.

Before this change, steps 1 and 2 ran one after the other, and so did the two halves of step 4. Python threads
can't share that work: one interpreter runs Python on one core at a time. Running the CSV package in a thread next
to the link facts was measured at 148.9 s, against 116.0 s one after the other.

## The change

On a 4-core machine, Python can use a second core only from a second process. Checks of 5,000 pages or more now run
two of these steps in a short-lived helper process (`qc6/child_process.py`):

* **After the crawl:** the per-check CSV package runs in the helper. Link facts and page weight run at the same
  time in the main process. The import waits for all three, as before.
* **Report ZIP:** the workbooks are built in the helper while the management report is built in the main process.
  The management report is then copied in under the same name as before.

Nothing else changes: the same functions, arguments, files and order of database writes. The CSV package writes
the run's own SQLite file. Page weight writes to that same file only briefly at its end, and SQLite's lock
(30 s timeout) keeps the two apart, as it already did for the crawl. Smaller checks run exactly as before.

Safety:

* If a helper can't be started (no process allowed, out of memory), the step runs in a thread as before, with a
  warning in the log.
* If the helper dies mid-way, the same fallback applies.
* An error inside the step itself is raised exactly as before.
* If a check is stopped, the helper is stopped with it.

## Results at 50,000 pages

### After the crawl (one check of each, same code apart from the helper)

| | before (helper off) | after | change |
|---|---:|---:|---:|
| CSV package + link facts + page weight | 131.5 to 147.7 s ¹ | 101.2 s | −30 to −46 s |
| Import | 82.8 to 94.4 s ¹ | 95.3 s | same |
| Crawl speed | 78.5 to 81.8 pages/s ¹ | 81.3 pages/s | same |
| Peak memory, main process | 2,010 to 2,130 MB ¹ | 2,005 MB | same |
| Peak memory, helper (CSV package) | — | 155 MB | +155 MB while it runs |

¹ Two runs with the helper off: one before this change (from SPEED_50K), one on this branch with the helper
switched off. The range is run-to-run variation on this machine.

Same answers: findings 441,289 · 70745ede14f0d7c2, fixes 50,253 · 98a993c8a58347ee, score 43.5 ·
92e0744d733264d1, all identical. Findings with evidence, both fixture hosts normalised: cde74416134aadb0 in both.

### Report ZIP (same 50K check, built the way the report worker builds it, alternating)

| | helper off | helper on |
|---|---:|---:|
| Build time, 4 runs each | 111.2 · 111.5 · 113.5 · 114.8 s | 76.9 · 76.6 · 76.9 · 78.5 s |
| Peak memory, main process | 433 MB | 372 MB |
| Peak memory, helper | — | 149 MB |
| ZIP size | 95.6 MB | 95.6 MB |

The two ZIPs have the same 28 files. Of the 120 parts inside the workbooks, every one is identical apart from the
build time: one "made at" cell in five workbooks and one line of the README.

### Crawl end to Excel ZIP ready

| | before | after |
|---|---:|---:|
| Post-crawl steps + import | 221 to 249 s | 202 s |
| Report ZIP | about 111 s | about 77 s |
| **Total** | **about 332 to 360 s** | **about 279 s** |

About a minute (16 to 22%) less at 50K. The wait does not go to zero: what remains is single-thread work on 2.1
million link rows, and a 4-core machine leaves about two cores for it while PostgreSQL and the web server use the
rest. A bigger cut would need the work itself redesigned (for example, not writing every link row to CSV and Excel
for every check), which is outside the agreed code-only scope.

## A 1,000 pages a minute speed

The new speed choice **1,000 pages a minute** (`pages_1000`) holds 18 requests a second from the first minute.
QC sends about 1.07 requests per page, so that is about 1,000 pages a minute. It never rises above 18, and QC
still slows down whenever the site pushes back (429, 503, timeouts). The other speeds are unchanged. Large site is
still the default for lists of 50,000 pages or more: it starts at 16 and rises to 18.

| Pages | Estimate at 18 a second |
|---:|---:|
| 50,000 | about 51 min |
| 200,000 | about 3 h 25 min |

Agree the rate with the site's CDN team before using it.

## Tests

* `tests/test_parallel_steps.py`:
  * The helper on its own: it returns a result, raises the step's own error, runs in-process when no process is
    allowed, recovers from a child that dies, and stops the child when cancelled.
  * The two real paths forced on for a small fixture check, compared with the old path:
    * the same findings and the same CSV files with the same row counts;
    * the CSV package built again from that check's database, in this process and in the helper: byte-for-byte the
      same;
    * a report ZIP with the same files and values.
* `tests/test_presets.py`: the new speed is 18 / 18, about 1,000 pages a minute, offered but never the default.
* `tests/test_api.py`: the preset list includes it.
