# Post-PERF integration validation (PERF-1A–1H, FU-01–FU-04, FU docs)

Main: `bb4a2b7957e005381f2d6018f8931ceec80cd534` (unchanged during this work; nothing merged, nothing pushed to main).
Every result below was produced on the exact commit named next to it. Projections are marked as such.

Machine: 4 vCPU, 15 GiB RAM, Linux 6.18 (container), PostgreSQL 16 (local, `fsync=off` scratch cluster), Python
3.13.18 (also 3.11.18 / 3.12.3 where stated), Node 22.23, LibreOffice 24.2.7. Benchmark harness: `bench.py`
(PERF-1B), fixture sites `scripts/bench_site.py` (typical) and the 10K mixed fixture, rate cap 200 req/s, same
settings for every tree. Dependencies: the pinned `requirements.txt` (no PR changes it); a fresh virtualenv on
3.13.18 installs it cleanly and imports the app.

## 1. PR inventory

All open, unmerged, base `bb4a2b7`. Heads re-read from GitHub at the start and the end of this work: unchanged.

| PR | Head | CI at head (test / wheels / macOS) | Own tests on own head | Verdict |
|---|---|---|---|---|
| [#116](https://github.com/shivtej1201/qc_6/pull/116) PERF-1A/1B docs | `b66b3199` | ✓ / ✓ / ✓ (one earlier macOS run cancelled: no runner) | docs | PASS WITH FOLLOW-UPS |
| [#117](https://github.com/shivtej1201/qc_6/pull/117) 1E findings COPY | `de88c7b7` | ✓ / ✓ / ✓ | 3 passed | PASS |
| [#118](https://github.com/shivtej1201/qc_6/pull/118) 1G API / frontend | `c1b067da` | ✓ / ✓ / ✓ (+1 cancelled: no runner) | 2 passed; vitest 80 passed; build = committed `web/dist` | PASS |
| [#119](https://github.com/shivtej1201/qc_6/pull/119) 1D shared parse | `132d53d2` | ✓ / ✓ / ✓ (+1 cancelled: no runner) | 812 passed; real-HTML check (§9) | PASS |
| [#120](https://github.com/shivtej1201/qc_6/pull/120) 1F lifecycle | `d76586c4` | ✓ / ✓ / ✓ | 3 passed | PASS WITH FOLLOW-UPS |
| [#121](https://github.com/shivtej1201/qc_6/pull/121) 1C workers | `3c8c1656` | ✓ / ✓ / ✓ | 19 passed | PASS WITH FOLLOW-UPS |
| [#122](https://github.com/shivtej1201/qc_6/pull/122) 1H acceptance docs | `9ef67c6e` | ✓ / ✓ / ✓ (+1 cancelled: no runner) | docs | PASS WITH FOLLOW-UPS |
| [#123](https://github.com/shivtej1201/qc_6/pull/123) FU-01 Excel rows | `89dc75ab` | ✓ / ✓ / ✓ (+1 cancelled: no runner) | 11 passed | PASS WITH FOLLOW-UPS (Microsoft Excel not tested) |
| [#124](https://github.com/shivtej1201/qc_6/pull/124) FU-03 tickets API | `a3b1230a` | ✓ / ✓ / ✓ (+1 cancelled: no runner) | 7 passed | PASS |
| [#125](https://github.com/shivtej1201/qc_6/pull/125) FU-02 recheck | `98cd0092` | ✓ / ✓ / ✓ | 7 passed | PASS |
| [#126](https://github.com/shivtej1201/qc_6/pull/126) FU-04 import memory | `e4ead01b` | ✓ / ✓ / ✓ | 11 passed | PASS |
| [#127](https://github.com/shivtej1201/qc_6/pull/127) FU-04–07 docs | `b9449bec` | ✓ / ✓ / ✓ (+1 cancelled: no runner) | docs | PASS |

"Cancelled: no runner" = GitHub's message *"The job was not acquired by Runner of type hosted even after multiple
attempts"* (macOS capacity), not a test result; every head also has a successful macOS run.

Follow-ups carried by the verdicts: #116/#122 — state the basis next to each estimate (24.9 h for 1M pages = 1.075
requests per page at 12 req/s, the measured mix; 23.1 h = the floor at exactly 1 request per page; both correct on their
own basis). #120 — lifecycle equality is proven on synthetic data and on single checks (§4); a second-check
(verify/regress) comparison on a real dataset was not run. #121 — §10. #123 — §6, Microsoft Excel.

## 2. Integration branch

`integration/perf-fu-validation` = `bb4a2b7` + `git merge --no-ff` of every head in this order: #117, #120, #119, #121,
#118, #125, #126, #123, #124, #116, #122, #127 → **`2b1f664`**. Pushed (not main, no PR) only so CI runs on it.

- **One conflict: #118 × #126 in `qc6/linkgraph.py` `load_edges`.** #118 added `sources_in_index` (filter the
  query for the crawl diagram), #126 reads the rows in blocks of 100,000 into `array('q')`. Resolved by keeping both: #118's
  parameter chooses the query, #126's block loop reads it. No behaviour change to either; neither PR was changed. When
  the second of the two is merged into main, the same resolution is needed (or a rebase of the later one).
- No other conflicts (`qc6/api/app.py` is touched by #118, #121, #124; `README.md` by #123, #125; the engine by #119,
  #121, #125 — all merged cleanly). pyflakes: no new warnings against main.
- No PR adds a migration or changes a dependency.

## 3. Test results on the integration head `2b1f664`

| Suite | Result |
|---|---|
| Backend, full (`pytest`, Python 3.13.18, real PostgreSQL 16 + Chromium) | **2,969 passed**, 0 failed, 0 skipped (26 min 41 s) = main's 2,094 + every PR's added tests |
| Frontend vitest | **80 passed** (12 files) |
| `tsc --noEmit` + `vite build` | OK; a fresh build is byte-identical to the committed `web/dist` (same as #118) |
| The 9 PRs' own test files under **Python 3.11.18** (pinned requirements, fresh venv) | **875 passed** |
| Every changed `.py` file / the whole app source, parsed by 3.11.18 and 3.12.3 | no syntax errors |
| GitHub CI (push run 51784060454) | test ✓, wheels ✓, macOS ✓ (attempt 3; attempts 1–2 cancelled: no runner) |

## 4. Data equivalence and memory (benchmarks, measured)

| Tree | Dataset | URLs ok / failed | HTTP requests | Crawl s | Import s | Report package s | Total s | Peak RSS MB | PG DB MB | Findings | Fixes | fixes / score sha |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| main | 10K mixed | 10,000 / 610 | 11,210 | 738.8 | 42.2 | 43.63 | 781.6 | 1277.4 | 182 | 247,142 | 12,221 | `a3b8dccb` / `e8d5bb38` |
| FU-04 | 10K mixed | 10,000 / 610 | 11,210 | 738.1 | 42.6 | 44.8 | 780.8 | 870.6 | 182 | 247,142 | 12,221 | `a3b8dccb` / `e8d5bb38` |
| integration | 10K mixed | 10,000 / 610 | 11,210 | 607.7 | 38.6 | 49.99 | 646.4 | 943.7 | 183 | 247,142 | 12,221 | `a3b8dccb` / `e8d5bb38` |
| main | 50K typical | 50,000 / 0 | 50,752 | 798.5 | 187.4 | 96.7 | 986.2 | 2616.0 | 460 | 427,956 | 50,253 | `98a993c8` / `92e0744d` |
| FU-04 | 50K typical | 50,000 / 0 | 50,752 | 793.6 | 181.9 | 97.45 | 975.8 | 2047.8 | 460 | 427,956 | 50,253 | `98a993c8` / `92e0744d` |
| integration | 50K typical | 50,000 / 0 | 50,752 | 807.1 | 129.9 | 112.1 | 937.4 | 2064.9 | 460 | 427,956 | 50,253 | `98a993c8` / `92e0744d` |
| main | 100K typical | 100,000 / 0 | 100,752 | 1653.3 | 541.0 | 180.24 | 2194.9 | 4888.5 | 786 | 628,625 | 100,355 | `460154f0` / `0db586ae` |
| FU-04 | 100K typical | 100,000 / 0 | 100,752 | 1625.8 | 470.8 | 184.6 | 2097.3 | 3700.8 | 787 | 628,625 | 100,355 | `460154f0` / `0db586ae` |
| integration | 100K typical | 100,000 / 0 | 100,752 | 1630.5 | 226.1 | 206.02 | 1857.3 | 3729.2 | 790 | 628,625 | 100,355 | `460154f0` / `0db586ae` |

main and FU-04 rows: the PERF-FU-04 runs (same harness and settings, earlier the same day); integration rows: `2b1f664`. "URLs failed" at 10K mixed are the fixture's intentional error pages (4xx/5xx/timeouts), the same on every tree. PG DB = PostgreSQL database size after the check. Report package = the V5 CSV package step.

- **Digests.** 10K mixed: findings `4a84f3df`, fixes `a3b8dccb`, score `e8d5bb38` — identical on main, FU-04 and the
  integration branch (no capped fixes at 10K). 50K / 100K: fixes and score digests identical to main; the full
  findings digest differs between runs of the same dataset on **main too** (B8: the 20,000-row cap keeps rows in crawl
  order — gate 1). The order-independent digest (every fix's stored count + every finding of the uncapped fixes, base
  address normalised) is equal to main's: 50K fix counts `4b26156d` / uncapped findings `dca611b4`; 100K fix counts `ac5d61ff` / uncapped findings `d1fe05df`. Three runs of the same 100K dataset (main, FU-04, integration) gave three different full findings digests (`883aaf73`, `c60895d3`, `bbdefb06`) — B8, present on main.
- **Fix identity / de-duplication.** Fix count, fix keys (inside the fixes digest), per-fix counts and the score are
  identical; #117's COPY path keeps `ON CONFLICT DO NOTHING` and the insert order (its tests compare row by row; 2.2 M
  stored findings in four databases all have an object as evidence — no `NULL`, no JSON `null`).
- **Speed.** 10K mixed crawl 14.9 → 18.8 pages/s (#119), end to end 781.6 → 646.4 s. 50K import 187.4 → 129.9 s.
  The report-package step looked slower in the integration rows (43.6 → 50.0 s at 10K, 96.7 → 112.1 s at 50K, 180.2 → 206.0 s at 100K): its code is unchanged by
  every PR, and timed back to back on the same crawl file it is the same (main 47.9 / 48.4 s, integration 46.1 /
  47.5 s); the 10K and 50K integration runs shared the CPU with the test suite. The 100K difference was not re-timed (its crawl file was not kept); crawl files are the same size on every tree (3.13 GB at 100K). Timings in the table are therefore indicative;
  peak RSS and digests are not affected by that.
- **Memory.** Peak RSS 10K 1,277 → 944 MB, 50K 2,616 → 2,065 MB, 100K 4,888 → 3,729 MB (FU-04 alone 3,701). The integration peak at 10K is
  73 MB above FU-04 alone (871 MB); not investigated further (within run-to-run spread of the crawl phase seen before,
  +50 MB here in the crawl maximum). Memory per page at 100K: ≈ 49 KB (main) → ≈ 37 KB. Import time at 100K: 541 s (main) → 471 s (FU-04) → 226 s (integration, all PRs together; not attributed per PR here).
- **Memory between phases.** RSS falls after the import (50K: peak 2,065 MB, end 1,190 MB; the end value is the
  process's retained heap, the worker scale run in §10 shows it levels off over consecutive checks rather than growing).

## 5. Migrations and database initialisation

- Fresh database migrated by the integration tree: 33 migrations; again: 0. A database created by main and then
  opened by the integration tree: 0 to apply. `pg_dump -s` of a main-created and an integration-created database:
  identical (only pg_dump's random `\restrict` token differs); same `schema_migrations` list. The 100K main database
  (`perf1_L100k`) also needed nothing.
- The launcher on the integration tree (§12) created the database objects on first start (33 migrations listed).

## 6. FU-01 Excel (row limit) — workbook reconciliation

Method: the audit workbook built by the integration tree, every `QC Problem Pages*` sheet read back with openpyxl in
order, each row hashed; the same rows from PostgreSQL (`DETAIL_SQL`, export order) and from the ZIP/CSV download.

| Case | Findings | Sheets (data rows) | DB = ZIP/CSV = workbook |
|---|---|---|---|
| 50K mixed, real limit 1,048,576 | 1,086,762 | `QC Problem Pages` 1,048,575 + `QC Problem Pages_2` 38,187 | **equal** (`ecaab73f`); main left out 38,188 rows |
| 10K mixed, limit = rows + header (fits exactly) | 247,142 | 1 sheet, 247,142 | equal |
| limit one short | 247,142 | 247,141 + `_2` 1 | equal |
| limit two short | 247,142 | 247,140 + `_2` 2 | equal |
| limit 100,001 | 247,142 | 100,000 + `_2` 100,000 + `_3` 47,142 | equal |
| no findings | 0 | 1 sheet with the note "No page has a problem." (as on main) | 0 = 0 = 0 data rows |

- Contents sheet: "Part k of m: rows a to b of N" on every part, and "Excel holds N rows a sheet: … go on over numbered
  sheets (_2, _3 …), and nothing is left out." Header row repeated on each part. ZIP integrity check passes.
- **Formula injection:** three hostile values (`=HYPERLINK(…)`, `@SUM(1+1)*cmd|' /C calc'!A0`, `+1+1`) placed on the
  last rows (so on the third sheet): stored as text with a leading apostrophe; the workbook contains **no** formula
  cells; reconciliation still equal.
- **LibreOffice 24.2** (headless, every sheet exported): reads 1,048,575 + 38,187 = 1,086,762 data rows.
- **Microsoft Excel: not tested** — no Windows or macOS machine with Excel is available to this environment and none is
  attached. Excel compatibility is **not claimed**. The 50K workbook (44 MB) is kept for a manual check
  (checklist in §14).

## 7. FU-02 dead-link recheck — restart comparison (real engine, real HTTP)

Harness `restart_cmp.py`: 40 pages; links found on pages 5+; the server counts every request per path and phase; the
same workload, settings and interruption point for main, FU-02 and the integration tree. One second check = 3 requests
(the engine's own retries).

| Scenario | main | FU-02 = integration |
|---|---|---|
| a. stop after 20 pages (before the second check), resume | after resume **no second check**: 2 dead links, a flaky link and a 503 link keep their first-try result; dead links 3 requests each | the 4 links are rechecked after resume: 3 confirmed dead, the flaky one **recovered** (200); dead links 6 requests each |
| b. stop 5 s into the second check (4 links, all started) | all rechecked before the stop; identical results and request counts | identical to main |
| c. as b with 12 dead links (stop with rechecks queued) | 8 confirmed; **4 never rechecked** (3 requests each), not retried after resume | 4 confirmed before the stop, the other 8 after resume: **every link exactly 6 requests**, 12 confirmed |
| d. 429 + `Retry-After: 2` ×3, then 200; 503 + `Retry-After: 2` ×3, then 200 | both end Working (the 503 "worked on a second check"), 4 requests each | identical to main |

No retry is lost (c: every link gets its second check) and none is duplicated (no link gets more than one first check
and one second check; requests per link equal across trees wherever both complete). Temporary failures are not left as
broken (a: the flaky link recovers; d). Not performed: a PostgreSQL interruption during the recheck (the recheck writes
only the crawl's SQLite file; PostgreSQL is used after the crawl) and a power-loss style kill (covered by #121's
recovery path, §10).

## 8. FU-03 internal tickets API

- **Existing callers unchanged.** The frontend (`web/src/api.ts`) and the exports, mailer and SMT report call without
  `limit`: `list_for_site` output for every view, per check and with a search is **byte-identical** to main on three
  databases (10K mixed 2.4 MB JSON, 100K typical, 50K mixed 10.5 MB JSON / 1,553 tickets).
- **Pages = the list** (50K mixed, every view, per check, with a search; limits 500 and 37): the pages concatenated
  equal the whole list in the same order, 0 duplicates, 0 missing, `total` constant. First page equals the first 50 of
  the whole list object by object; last partial page correct; offset past the end → 0 tickets with the right `total`;
  empty view and empty search → 0 / 0; one ticket by id equals the same ticket in the whole list.
- **Invalid parameters:** `limit=0`, `limit=501`, `offset=-1`, `limit=x` → 422 (#124's test, passing).
- **Latency / memory (50K mixed):** whole list 21.6 s (main) → 2.7 s; per check 54.0 s → 2.5 s; first page of 50: 2.4 s,
  1 MB Python peak, 113 KB JSON (whole list: 6.9 MB peak, 3.4 MB JSON).
- **Query plan.** Of a first page's 2.4 s, one statement takes ≈ 2.2 s: the per-group distinct-page count reads
  every finding of the site (index-only scan on `findings(run_id, fix_id, page_url, subject)`, 1,086,762 rows) and sorts
  them with an 83 MB external merge. The index is used; the cost is the work itself. A follow-up could restrict that
  count to the page's groups (P2, no index or schema change needed). No defect found; no corrective PR.

## 9. #119 shared parse on real HTML

74 real pages (60 from the configured site, robots.txt honoured, 1 request/s; 14 public pages from package-registry and
project sites; 13 MB, 11,539 links), compared with #119's own test helpers (old separate passes vs one tokenization):
**71 identical on every field** (raw links, collapsed relationships, the whole V5 parser state, layout SimHash, SEO
elements with line numbers). The other 3 (520 KB, 1.16 MB, 1.17 MB) differ only in the SimHash because the helper skips
the production guard: `FingerprintEngine._parse_and_classify` uses the shared parse only for pages up to 400,000
characters (the skeleton's cut) and the old passes above it — so in production those pages take the unchanged path.
Shared parse 1.68 s vs 2.28 s for the old passes on this corpus.

## 10. #121 workers

- **Shutdown and resume (integration tree):** 6,000-page site, SIGTERM mid-crawl at 2,072 pages → worker exits 0 in
  32.3 s, the check goes back to `queued`, a new worker resumes it to `completed`: 6,000 pages, 90,184 findings, 6,186
  fixes, score 43.3, per-rule findings hash `7d70684e…` — identical to the uninterrupted run and to #121's own run.
- **One site never runs twice:** `CLAIM_SQL` + per-site advisory lock + re-check (tests pass; scale run below).
- **PostgreSQL connections:** each process has a pool of at most 10 (`qc6/db/pool.py`); 8 workers × 10 + the web app's
  10 = 90 of the default 100 (3 reserved for superusers → 93 used at most). Fits, little headroom; the web app's SSE
  stream holds one pooled connection per open live view (pre-existing). Measured (4 sites × 2,500 pages, sampled every 2 s): at most 4 / 5 / 9 connections with 1 / 2 / 4 workers — about 2 per busy worker, far under the pool cap.
- **`$1::int` in the per-site lock:** `sites.id` is BIGSERIAL; the cast fails only above 2,147,483,647 sites. Latent (P3);
  fix when touched: `pg_advisory_xact_lock(hashtextextended('qc6.claim.site:' || $1, 0))`.
- **Scaling (integration tree):** 4 sites × 2,500 pages: 1 worker 248.4 s, 2 workers 122.4 s, 4 workers 61.1 s (4.07×);
  every check still takes ≈ 57–65 s whatever the number of workers — the gain is across sites, never within one site.
  Never two checks of one site at once; every check 2,500 pages and 37,692 findings with any number of workers.
- **Worker memory:** one worker process running the 4 checks one after another: RSS starts at 116 MB, peaks at
  424 / 521 / 526 / 534–558 MB during the checks and sits at ≈ 420–480 MB between them (glibc keeps the freed heap) —
  a plateau after the second check, not growth per check. 4 workers at once: ≈ 350 MB peak each at 2,500 pages.
  Each running check needs its own memory (≈ 0.9 GB at 10K mixed, ≈ 3.7 GB at 100K, from §4): N workers need N times
  that if N large checks run together.
- **Windows launcher:** not run (no Windows machine or runner). Static review: workers start with
  `CREATE_NEW_PROCESS_GROUP` and are stopped with `CTRL_BREAK_EVENT`, one supervisor per worker, the same pattern as the
  single worker on main; stop is sequential (worst case N × 30 s). Not validated.

## 11. Crawl-file index, worker-count and other gates

See [POST_PERF_APPROVAL_GATES.md](POST_PERF_APPROVAL_GATES.md): the crawl-file index was measured on a copy of the 10K
crawl file and gives no gain (close the gate); B8, FU-06, XlsxWriter, streaming import and same-site parallelism wait
for approval.

## 12. Platforms

| Platform | Status | Evidence |
|---|---|---|
| Linux | **Validated** | full suite 2,969 passed (3.13.18), 875 focused on 3.11.18, CI `test` ✓ on every head and on `2b1f664`; launcher with 2 workers: page 200 in 2 s, 33 migrations on a new database, 2 workers registered with heartbeats, 6 PostgreSQL connections; Ctrl+C (SIGINT to the process group) → everything stopped in 2.2 s, no process or connection left. Application logs go to the console (no log file; run events are stored in PostgreSQL) — existing design. |
| macOS | **CI only** | every PR head has a passing `macos` job; integration head `2b1f664`: full suite **passed** on macOS (attempt 3; attempts 1 and 2 were cancelled with "not acquired by Runner") |
| Windows | **Not validated** | no Windows CI job exists (adding one is P7.2's scope, which is not to be modified) and no Windows machine is available. Windows launcher behaviour: static review only (§10). |

## 13. Known defects and risks

| Prio | Item | Where | Status |
|---|---|---|---|
| P1 | B8: stored example rows of capped fixes depend on crawl order; duplicates use the cap (ENV_URL_DEV 6,667 of 20,000) | `analysis.apply` (main) | proposal, gate 1 |
| P1 | Import memory ≈ 37 KB a page (100K measured); 250K+ will not fit beside PostgreSQL on 15 GiB (projection) | import | proposal, gate 6 |
| P1 | No requests-per-second limit for other hosts | engine | proposal, gate 2 |
| P1 | Microsoft Excel never opened the continuation workbook | FU-01 | manual check needed (§14) |
| P2 | Windows not validated (launcher, multiple workers) | platform | needs a Windows run (P7.2 or a manual check) |
| P2 | Tickets first page 2.4 s at 1.09 M findings: one O(findings) count | FU-03 | follow-up, no schema change |
| P2 | #118 × #126 conflict in `load_edges` must be resolved again when merged into main | merge order | resolution documented (§2) |
| P3 | `$1::int` per-site lock cast (BIGSERIAL ids > 2^31) | #121 | latent |
| P3 | 8 workers use 90 of 100 PostgreSQL connections | #121 | document / cap |
| P3 | #120 lifecycle not compared on a second check of a real dataset | #120 | follow-up test |

No defect was found in any PR's own change during integration; no corrective PR was opened.

## 14. Manual Microsoft Excel checklist (Windows and macOS)

Open the 50K mixed workbook (1,086,762 page rows) and a small one:

1. Opens without a repair prompt; sheet tabs `Contents`, `Executive Summary`, `QC Problems`, `QC Problem Pages`,
   `QC Problem Pages_2`.
2. `QC Problem Pages`: last row is row 1,048,576 (Ctrl+↓); `_2` starts with the next page row and has 38,187 data rows
   under the same header.
3. Contents: the two "Part k of 2" lines and their row ranges; the Open links go to the right sheets.
4. Filters and frozen header on both parts; dates show as dates; HTTP status is a number; "no answer" is text.
5. A cell beginning with `'=` / `'@` / `'+` shows as text, never runs.
6. Save as a new file and reopen: no data loss warning beyond Excel's usual.

Record Excel version, OS, and each answer; only then can Excel compatibility be claimed.
